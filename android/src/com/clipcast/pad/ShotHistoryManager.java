package com.clipcast.pad;

import android.content.ContentResolver;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.widget.ImageView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class ShotHistoryManager {
    private static final int MAX_HISTORY = 120;
    private static final int MAX_THUMB_BYTES = 36 * 1024 * 1024;
    private static final int CARD_MAX_EDGE = 1920;
    private static final int CARD_MAX_PIXELS = 4_000_000;
    private static final int FULL_MAX_EDGE = 4096;
    private static final int FULL_MAX_PIXELS = 16_000_000;

    private static final String HISTORY_FILE = "shot_history.json";
    private static final String THUMBS_DIR = "thumbs";

    private static final Handler MAIN_HANDLER = new Handler(Looper.getMainLooper());
    private static final ExecutorService IO_EXECUTOR = Executors.newSingleThreadExecutor();
    private static final ExecutorService IMAGE_EXECUTOR = Executors.newFixedThreadPool(2);

    private static final Object INIT_LOCK = new Object();
    private static volatile boolean initialized = false;
    private static volatile boolean loading = false;

    private static final LinkedHashMap<String, Bitmap> THUMB_CACHE = new LinkedHashMap<>(32, 0.75f, true);
    private static int cachedBytes = 0;

    public interface BitmapCallback {
        void onLoaded(Bitmap bitmap, boolean isFullRes);
    }

    private ShotHistoryManager() {
    }

    private static Bitmap getCachedThumb(String key) {
        synchronized (THUMB_CACHE) {
            Bitmap b = THUMB_CACHE.get(key);
            if (b != null && b.isRecycled()) {
                THUMB_CACHE.remove(key);
                return null;
            }
            return b;
        }
    }

    private static void putCachedThumb(String key, Bitmap bmp) {
        if (key == null || bmp == null || bmp.isRecycled()) return;
        int sz = bmp.getByteCount();
        synchronized (THUMB_CACHE) {
            Bitmap prev = THUMB_CACHE.put(key, bmp);
            if (prev != null && prev != bmp && !prev.isRecycled()) {
                cachedBytes = Math.max(0, cachedBytes - prev.getByteCount());
            }
            cachedBytes += sz;
            Iterator<Map.Entry<String, Bitmap>> it = THUMB_CACHE.entrySet().iterator();
            while (cachedBytes > MAX_THUMB_BYTES && it.hasNext()) {
                Map.Entry<String, Bitmap> eldest = it.next();
                Bitmap eb = eldest.getValue();
                if (eb != null && !eb.isRecycled()) {
                    cachedBytes = Math.max(0, cachedBytes - eb.getByteCount());
                }
                it.remove();
            }
        }
    }

    private static void removeCachedThumb(String key) {
        synchronized (THUMB_CACHE) {
            Bitmap prev = THUMB_CACHE.remove(key);
            if (prev != null && !prev.isRecycled()) {
                cachedBytes = Math.max(0, cachedBytes - prev.getByteCount());
            }
        }
    }

    private static void clearCachedThumbs() {
        synchronized (THUMB_CACHE) {
            THUMB_CACHE.clear();
            cachedBytes = 0;
        }
    }

    private static String safeFileKey(String id) {
        return id.replaceAll("[^a-zA-Z0-9._-]", "_");
    }

    private static File getHistoryFile(Context ctx) {
        return new File(ctx.getApplicationContext().getFilesDir(), HISTORY_FILE);
    }

    private static File getThumbFile(Context ctx, String id) {
        File dir = new File(ctx.getApplicationContext().getCacheDir(), THUMBS_DIR);
        if (!dir.exists()) {
            dir.mkdirs();
        }
        return new File(dir, safeFileKey(id) + "_hd.webp");
    }

    public static Bitmap decodeBytesSmart(byte[] data, int maxEdge, int maxPixels) {
        if (data == null || data.length == 0) return null;
        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(data, 0, data.length, bounds);
        int sample = computeSampleSize(bounds.outWidth, bounds.outHeight, maxEdge, maxPixels);
        BitmapFactory.Options opts = new BitmapFactory.Options();
        opts.inSampleSize = sample;
        opts.inPreferredConfig = Bitmap.Config.ARGB_8888;
        return BitmapFactory.decodeByteArray(data, 0, data.length, opts);
    }

    private static int computeSampleSize(int w, int h, int maxEdge, int maxPixels) {
        if (w <= 0 || h <= 0) return 1;
        int sample = 1;
        while ((w / sample) > maxEdge
                || (h / sample) > maxEdge
                || ((long) (w / sample) * (h / sample)) > maxPixels) {
            sample *= 2;
        }
        return sample;
    }

    public static void loadIfNeeded(Context ctx, Set<String> seenIds, Runnable onLoaded) {
        if (initialized) {
            if (onLoaded != null) {
                MAIN_HANDLER.post(onLoaded);
            }
            return;
        }
        synchronized (INIT_LOCK) {
            if (initialized || loading) {
                return;
            }
            loading = true;
        }
        Context appCtx = ctx.getApplicationContext();
        IO_EXECUTOR.execute(() -> {
            List<ClipCastService.SavedRecord> loaded = new ArrayList<>();
            try {
                File f = getHistoryFile(appCtx);
                if (f.exists() && f.isFile()) {
                    String raw = readFileUtf8(f);
                    JSONArray arr = new JSONArray(raw);
                    for (int i = 0; i < arr.length() && i < MAX_HISTORY; i++) {
                        JSONObject obj = arr.optJSONObject(i);
                        if (obj == null) continue;
                        String id = obj.optString("id", "");
                        String info = obj.optString("info", "");
                        String uriStr = obj.optString("uri", "");
                        long savedAt = obj.optLong("savedAt", 0L);
                        if (id.isEmpty() || uriStr.isEmpty()) continue;
                        loaded.add(new ClipCastService.SavedRecord(id, info, Uri.parse(uriStr), savedAt));
                        if (seenIds != null) {
                            seenIds.add(id);
                        }
                    }
                }
            } catch (Throwable ignored) {
            }

            synchronized (ClipCastService.recentSaved) {
                if (!loaded.isEmpty()) {
                    List<ClipCastService.SavedRecord> merged = new ArrayList<>(ClipCastService.recentSaved);
                    for (ClipCastService.SavedRecord rec : loaded) {
                        boolean exists = false;
                        for (ClipCastService.SavedRecord cur : merged) {
                            if (cur.id.equals(rec.id)) {
                                exists = true;
                                break;
                            }
                        }
                        if (!exists) {
                            merged.add(rec);
                        }
                    }
                    while (merged.size() > MAX_HISTORY) {
                        merged.remove(merged.size() - 1);
                    }
                    ClipCastService.recentSaved.clear();
                    ClipCastService.recentSaved.addAll(merged);
                }
            }

            synchronized (INIT_LOCK) {
                initialized = true;
                loading = false;
            }
            if (onLoaded != null) {
                MAIN_HANDLER.post(onLoaded);
            }
        });
    }

    public static void addRecord(Context ctx, ClipCastService.SavedRecord rec, Bitmap cardPreview) {
        Context appCtx = ctx.getApplicationContext();
        if (cardPreview != null && !cardPreview.isRecycled()) {
            putCachedThumb(rec.id, cardPreview);
        }
        List<ClipCastService.SavedRecord> snapshot;
        List<String> droppedIds = new ArrayList<>();
        synchronized (ClipCastService.recentSaved) {
            for (int i = ClipCastService.recentSaved.size() - 1; i >= 0; i--) {
                if (ClipCastService.recentSaved.get(i).id.equals(rec.id)) {
                    ClipCastService.recentSaved.remove(i);
                }
            }
            ClipCastService.recentSaved.add(0, rec);
            while (ClipCastService.recentSaved.size() > MAX_HISTORY) {
                ClipCastService.SavedRecord removed = ClipCastService.recentSaved.remove(ClipCastService.recentSaved.size() - 1);
                droppedIds.add(removed.id);
            }
            snapshot = new ArrayList<>(ClipCastService.recentSaved);
        }
        synchronized (INIT_LOCK) {
            initialized = true;
        }

        IO_EXECUTOR.execute(() -> {
            if (cardPreview != null && !cardPreview.isRecycled()) {
                saveThumbToCache(appCtx, rec.id, cardPreview);
            }
            for (String oldId : droppedIds) {
                removeCachedThumb(oldId);
                File oldThumb = getThumbFile(appCtx, oldId);
                if (oldThumb.exists()) {
                    oldThumb.delete();
                }
            }
            persistList(appCtx, snapshot);
        });
    }

    public static void clearHistory(Context ctx, Runnable onCleared) {
        Context appCtx = ctx.getApplicationContext();
        synchronized (ClipCastService.recentSaved) {
            ClipCastService.recentSaved.clear();
        }
        clearCachedThumbs();
        IO_EXECUTOR.execute(() -> {
            try {
                File f = getHistoryFile(appCtx);
                if (f.exists()) f.delete();
                File dir = new File(appCtx.getCacheDir(), THUMBS_DIR);
                File[] files = dir.listFiles();
                if (files != null) {
                    for (File tf : files) {
                        tf.delete();
                    }
                }
            } catch (Throwable ignored) {
            }
            if (onCleared != null) {
                MAIN_HANDLER.post(onCleared);
            }
        });
    }

    public static void bindThumbnail(Context ctx, ClipCastService.SavedRecord rec, ImageView iv) {
        iv.setTag(rec.id);
        Bitmap cached = getCachedThumb(rec.id);
        if (cached != null) {
            iv.setImageBitmap(cached);
            return;
        }
        iv.setImageDrawable(null);
        Context appCtx = ctx.getApplicationContext();
        IMAGE_EXECUTOR.execute(() -> {
            Bitmap bmp = null;
            try {
                File tf = getThumbFile(appCtx, rec.id);
                if (tf.exists() && tf.length() > 0) {
                    BitmapFactory.Options opts = new BitmapFactory.Options();
                    opts.inPreferredConfig = Bitmap.Config.ARGB_8888;
                    bmp = BitmapFactory.decodeFile(tf.getAbsolutePath(), opts);
                }
                if (bmp == null) {
                    bmp = decodeFromUri(appCtx.getContentResolver(), rec.uri, CARD_MAX_EDGE, CARD_MAX_PIXELS);
                    if (bmp != null) {
                        saveThumbToCache(appCtx, rec.id, bmp);
                    }
                }
                if (bmp != null && !bmp.isRecycled()) {
                    putCachedThumb(rec.id, bmp);
                }
            } catch (Throwable ignored) {
            }
            Bitmap result = bmp;
            MAIN_HANDLER.post(() -> {
                if (rec.id.equals(iv.getTag()) && result != null && !result.isRecycled()) {
                    iv.setImageBitmap(result);
                }
            });
        });
    }

    public static void loadFullBitmap(Context ctx, ClipCastService.SavedRecord rec, BitmapCallback cb) {
        Bitmap cached = getCachedThumb(rec.id);
        if (cached != null) {
            cb.onLoaded(cached, false);
        }
        Context appCtx = ctx.getApplicationContext();
        IMAGE_EXECUTOR.execute(() -> {
            Bitmap hiRes = null;
            try {
                hiRes = decodeFromUri(appCtx.getContentResolver(), rec.uri, FULL_MAX_EDGE, FULL_MAX_PIXELS);
                if (hiRes == null) {
                    File tf = getThumbFile(appCtx, rec.id);
                    if (tf.exists()) {
                        BitmapFactory.Options opts = new BitmapFactory.Options();
                        opts.inPreferredConfig = Bitmap.Config.ARGB_8888;
                        hiRes = BitmapFactory.decodeFile(tf.getAbsolutePath(), opts);
                    }
                }
            } catch (Throwable ignored) {
            }
            Bitmap finalBmp = hiRes;
            MAIN_HANDLER.post(() -> {
                if (finalBmp != null && !finalBmp.isRecycled()) {
                    cb.onLoaded(finalBmp, true);
                }
            });
        });
    }

    private static Bitmap decodeFromUri(ContentResolver resolver, Uri uri, int maxEdge, int maxPixels) {
        try {
            BitmapFactory.Options bounds = new BitmapFactory.Options();
            bounds.inJustDecodeBounds = true;
            try (InputStream is = resolver.openInputStream(uri)) {
                if (is == null) return null;
                BitmapFactory.decodeStream(is, null, bounds);
            }
            if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null;
            int sample = computeSampleSize(bounds.outWidth, bounds.outHeight, maxEdge, maxPixels);
            BitmapFactory.Options opts = new BitmapFactory.Options();
            opts.inSampleSize = sample;
            opts.inPreferredConfig = Bitmap.Config.ARGB_8888;
            try (InputStream is2 = resolver.openInputStream(uri)) {
                if (is2 == null) return null;
                return BitmapFactory.decodeStream(is2, null, opts);
            }
        } catch (Throwable e) {
            return null;
        }
    }

    @SuppressWarnings("deprecation")
    private static void saveThumbToCache(Context ctx, String id, Bitmap bmp) {
        File target = getThumbFile(ctx, id);
        File tmp = new File(target.getParentFile(), target.getName() + ".tmp");
        try (FileOutputStream fos = new FileOutputStream(tmp)) {
            bmp.compress(Bitmap.CompressFormat.WEBP, 95, fos);
            fos.flush();
        } catch (Throwable e) {
            tmp.delete();
            return;
        }
        if (target.exists()) target.delete();
        tmp.renameTo(target);
    }

    private static void persistList(Context ctx, List<ClipCastService.SavedRecord> list) {
        JSONArray arr = new JSONArray();
        for (ClipCastService.SavedRecord rec : list) {
            try {
                JSONObject obj = new JSONObject();
                obj.put("id", rec.id);
                obj.put("info", rec.info);
                obj.put("uri", rec.uri.toString());
                obj.put("savedAt", rec.savedAt);
                arr.put(obj);
            } catch (Throwable ignored) {
            }
        }
        File target = getHistoryFile(ctx);
        File tmp = new File(target.getParentFile(), HISTORY_FILE + ".tmp");
        try (FileOutputStream fos = new FileOutputStream(tmp)) {
            fos.write(arr.toString().getBytes(StandardCharsets.UTF_8));
            fos.flush();
        } catch (Throwable e) {
            tmp.delete();
            return;
        }
        if (target.exists()) target.delete();
        tmp.renameTo(target);
    }

    private static String readFileUtf8(File file) throws Exception {
        try (FileInputStream fis = new FileInputStream(file); ByteArrayOutputStream bos = new ByteArrayOutputStream()) {
            byte[] buf = new byte[4096];
            int n;
            while ((n = fis.read(buf)) != -1) {
                bos.write(buf, 0, n);
            }
            return bos.toString(StandardCharsets.UTF_8.name());
        }
    }
}
