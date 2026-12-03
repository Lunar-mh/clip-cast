package com.clipcast.pad;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Matrix;
import android.graphics.RectF;
import android.view.GestureDetector;
import android.view.MotionEvent;
import android.view.ScaleGestureDetector;
import android.widget.ImageView;

public class ZoomImageView extends ImageView implements
        ScaleGestureDetector.OnScaleGestureListener,
        GestureDetector.OnGestureListener,
        GestureDetector.OnDoubleTapListener {
    private static final float MIN_ZOOM = 1.0f;
    private static final float MAX_ZOOM = 6.0f;

    private final Matrix matrix = new Matrix();
    private final RectF drawableRect = new RectF();

    private float baseScale = 1.0f;
    private float currentZoom = 1.0f;
    private int bmpW = 0;
    private int bmpH = 0;

    private final ScaleGestureDetector scaleDetector;
    private final GestureDetector gestureDetector;

    public ZoomImageView(Context context) {
        super(context);
        setScaleType(ScaleType.MATRIX);
        scaleDetector = new ScaleGestureDetector(context, this);
        gestureDetector = new GestureDetector(context, this);
        gestureDetector.setOnDoubleTapListener(this);
    }

    public void setBitmapSmooth(Bitmap bmp) {
        if (bmp == null || bmp.isRecycled()) return;
        int newW = bmp.getWidth();
        int newH = bmp.getHeight();
        float oldZoom = currentZoom;
        float viewW = getWidth();
        float viewH = getHeight();

        float centerRatioX = 0.5f;
        float centerRatioY = 0.5f;
        boolean keepZoom = (bmpW > 0 && bmpH > 0 && viewW > 0 && viewH > 0 && oldZoom > 1.05f);
        if (keepZoom) {
            RectF cur = getMappedRect();
            if (cur.width() > 0 && cur.height() > 0) {
                centerRatioX = (viewW * 0.5f - cur.left) / cur.width();
                centerRatioY = (viewH * 0.5f - cur.top) / cur.height();
            }
        }

        bmpW = newW;
        bmpH = newH;
        setImageBitmap(bmp);

        if (viewW > 0 && viewH > 0) {
            if (keepZoom) {
                applyZoomAtRatio(oldZoom, centerRatioX, centerRatioY);
            } else {
                resetToFit();
            }
        }
    }

    @Override
    protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        super.onSizeChanged(w, h, oldw, oldh);
        if (w > 0 && h > 0 && bmpW > 0 && bmpH > 0) {
            resetToFit();
        }
    }

    @Override
    public boolean onTouchEvent(MotionEvent event) {
        boolean handled = scaleDetector.onTouchEvent(event);
        if (gestureDetector.onTouchEvent(event)) {
            handled = true;
        }
        return handled || super.onTouchEvent(event);
    }

    @Override
    public boolean onScale(ScaleGestureDetector detector) {
        if (bmpW <= 0 || bmpH <= 0) return false;
        float factor = detector.getScaleFactor();
        float targetZoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, currentZoom * factor));
        float applied = targetZoom / currentZoom;
        if (Math.abs(applied - 1.0f) < 1e-4f) return true;
        currentZoom = targetZoom;
        matrix.postScale(applied, applied, detector.getFocusX(), detector.getFocusY());
        fixTranslation();
        setImageMatrix(matrix);
        return true;
    }

    @Override
    public boolean onScaleBegin(ScaleGestureDetector detector) {
        return true;
    }

    @Override
    public void onScaleEnd(ScaleGestureDetector detector) {
    }

    @Override
    public boolean onDoubleTap(MotionEvent e) {
        if (bmpW <= 0 || bmpH <= 0) return true;
        if (currentZoom > 1.35f) {
            resetToFit();
        } else {
            float target = 2.6f;
            float factor = target / currentZoom;
            currentZoom = target;
            matrix.postScale(factor, factor, e.getX(), e.getY());
            fixTranslation();
            setImageMatrix(matrix);
        }
        return true;
    }

    @Override
    public boolean onDoubleTapEvent(MotionEvent e) {
        return false;
    }

    @Override
    public boolean onSingleTapConfirmed(MotionEvent e) {
        return false;
    }

    @Override
    public boolean onDown(MotionEvent e) {
        return true;
    }

    @Override
    public void onShowPress(MotionEvent e) {
    }

    @Override
    public boolean onSingleTapUp(MotionEvent e) {
        return false;
    }

    @Override
    public boolean onScroll(MotionEvent e1, MotionEvent e2, float distanceX, float distanceY) {
        if (bmpW <= 0 || bmpH <= 0 || currentZoom <= 1.01f) return false;
        matrix.postTranslate(-distanceX, -distanceY);
        fixTranslation();
        setImageMatrix(matrix);
        return true;
    }

    @Override
    public void onLongPress(MotionEvent e) {
    }

    @Override
    public boolean onFling(MotionEvent e1, MotionEvent e2, float velocityX, float velocityY) {
        return false;
    }

    private void resetToFit() {
        float vw = getWidth();
        float vh = getHeight();
        if (vw <= 0 || vh <= 0 || bmpW <= 0 || bmpH <= 0) return;
        baseScale = Math.min(vw / bmpW, vh / bmpH);
        currentZoom = 1.0f;
        float dx = (vw - bmpW * baseScale) * 0.5f;
        float dy = (vh - bmpH * baseScale) * 0.5f;
        matrix.reset();
        matrix.postScale(baseScale, baseScale);
        matrix.postTranslate(dx, dy);
        setImageMatrix(matrix);
    }

    private void applyZoomAtRatio(float targetZoom, float rx, float ry) {
        float vw = getWidth();
        float vh = getHeight();
        if (vw <= 0 || vh <= 0 || bmpW <= 0 || bmpH <= 0) return;
        baseScale = Math.min(vw / bmpW, vh / bmpH);
        currentZoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, targetZoom));
        float totalScale = baseScale * currentZoom;
        float targetW = bmpW * totalScale;
        float targetH = bmpH * totalScale;
        float tx = vw * 0.5f - targetW * rx;
        float ty = vh * 0.5f - targetH * ry;
        matrix.reset();
        matrix.postScale(totalScale, totalScale);
        matrix.postTranslate(tx, ty);
        fixTranslation();
        setImageMatrix(matrix);
    }

    private RectF getMappedRect() {
        drawableRect.set(0, 0, bmpW, bmpH);
        matrix.mapRect(drawableRect);
        return drawableRect;
    }

    private void fixTranslation() {
        float vw = getWidth();
        float vh = getHeight();
        if (vw <= 0 || vh <= 0 || bmpW <= 0 || bmpH <= 0) return;
        RectF r = getMappedRect();
        float dx = 0f;
        float dy = 0f;
        if (r.width() <= vw) {
            dx = (vw - r.width()) * 0.5f - r.left;
        } else if (r.left > 0) {
            dx = -r.left;
        } else if (r.right < vw) {
            dx = vw - r.right;
        }
        if (r.height() <= vh) {
            dy = (vh - r.height()) * 0.5f - r.top;
        } else if (r.top > 0) {
            dy = -r.top;
        } else if (r.bottom < vh) {
            dy = vh - r.bottom;
        }
        if (dx != 0f || dy != 0f) {
            matrix.postTranslate(dx, dy);
        }
    }
}
