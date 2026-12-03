package com.clipcast.pad;

import android.Manifest;
import android.app.Activity;
import android.app.ActivityManager;
import android.app.AlertDialog;
import android.app.Dialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Outline;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.PowerManager;
import android.provider.Settings;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewOutlineProvider;
import android.view.Window;
import android.view.WindowInsetsController;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.util.List;

public class MainActivity extends Activity implements ClipCastService.StateListener {
    private static final int REQ_NOTIF_PERM = 101;

    private static final int BG_PAGE = Color.parseColor("#F5F7FA");
    private static final int BG_CARD = Color.parseColor("#FFFFFF");
    private static final int BG_SUBTLE = Color.parseColor("#F1F5F9");
    private static final int BORDER_LIGHT = Color.parseColor("#E2E8F0");
    private static final int TEXT_MAIN = Color.parseColor("#0F172A");
    private static final int TEXT_MUTED = Color.parseColor("#64748B");
    private static final int ACCENT_BLUE = Color.parseColor("#2563EB");

    private TextView statusPill;
    private TextView statusDetail;
    private EditText urlInput;
    private Button discoverBtn;
    private LinearLayout pairRow;
    private EditText pairCodeInput;
    private Button pairVerifyBtn;
    private Button toggleBtn;
    private Button pullBtn;
    private Button notifPermBtn;
    private Button batteryBtn;
    private Button hideRecentsBtn;
    private Button hideNowBtn;
    private TextView galleryTitle;
    private TextView clearHistoryBtn;
    private LinearLayout recentContainer;

    private boolean showPairRow = false;
    private String lastRenderedGallerySig = "";

    private static final class RoundOutlineProvider extends ViewOutlineProvider {
        private final float radiusPx;

        RoundOutlineProvider(float radiusPx) {
            this.radiusPx = radiusPx;
        }

        @Override
        public void getOutline(View v, Outline outline) {
            outline.setRoundRect(0, 0, v.getWidth(), v.getHeight(), radiusPx);
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        try {
            buildUi();
            applyExcludeFromRecents();
            ShotHistoryManager.loadIfNeeded(this, ClipCastService.seenIds, this::refreshUi);
            getWindow().getDecorView().post(this::setupSystemBarsSafe);
            requestNotifPermIfNeeded();
        } catch (Throwable err) {
            TextView tv = new TextView(this);
            tv.setPadding(40, 80, 40, 40);
            tv.setTextColor(Color.RED);
            tv.setText("ClipCast 启动异常:\n" + err.toString());
            setContentView(tv);
        }
    }

    private void setupSystemBarsSafe() {
        try {
            Window w = getWindow();
            w.setStatusBarColor(BG_PAGE);
            w.setNavigationBarColor(BG_PAGE);
            if (Build.VERSION.SDK_INT >= 30) {
                WindowInsetsController ctrl = w.getInsetsController();
                if (ctrl != null) {
                    ctrl.setSystemBarsAppearance(
                            WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                                    | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS,
                            WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                                    | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
                    );
                }
            } else {
                w.getDecorView().setSystemUiVisibility(
                        View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
                );
            }
        } catch (Throwable ignored) {
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        applyExcludeFromRecents();
        ClipCastService.setListener(this);
        ShotHistoryManager.loadIfNeeded(this, ClipCastService.seenIds, this::refreshUi);
        refreshUi();
    }

    @Override
    protected void onPause() {
        applyExcludeFromRecents();
        ClipCastService.setListener(null);
        super.onPause();
    }

    @Override
    public void onStateChanged() {
        refreshUi();
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private GradientDrawable box(int fillColor, int radiusDp, int strokeColor) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fillColor);
        d.setCornerRadius(dp(radiusDp));
        if (strokeColor != 0) {
            d.setStroke(dp(1), strokeColor);
        }
        return d;
    }

    private void applyRoundOutline(View view, int radiusDp) {
        view.setClipToOutline(true);
        view.setOutlineProvider(new RoundOutlineProvider(dp(radiusDp)));
    }

    private void buildUi() {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(BG_PAGE);
        scroll.setFitsSystemWindows(true);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(18);
        root.setPadding(pad, dp(12), pad, pad);
        scroll.addView(root);

        // Top Header Row
        LinearLayout headerRow = new LinearLayout(this);
        headerRow.setOrientation(LinearLayout.HORIZONTAL);
        headerRow.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams hLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        hLp.bottomMargin = dp(12);
        root.addView(headerRow, hLp);

        LinearLayout titleBox = new LinearLayout(this);
        titleBox.setOrientation(LinearLayout.VERTICAL);
        headerRow.addView(titleBox, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        TextView title = new TextView(this);
        title.setText("ClipCast");
        title.setTextSize(21);
        title.setTypeface(null, Typeface.BOLD);
        title.setTextColor(TEXT_MAIN);
        titleBox.addView(title);

        statusDetail = new TextView(this);
        statusDetail.setTextSize(12);
        statusDetail.setTextColor(TEXT_MUTED);
        titleBox.addView(statusDetail);

        statusPill = new TextView(this);
        statusPill.setTextSize(12);
        statusPill.setTypeface(null, Typeface.BOLD);
        statusPill.setPadding(dp(12), dp(6), dp(12), dp(6));
        headerRow.addView(statusPill);

        // Compact Controls Row
        boolean wide = getResources().getConfiguration().screenWidthDp >= 640;
        LinearLayout topDeck = new LinearLayout(this);
        topDeck.setOrientation(wide ? LinearLayout.HORIZONTAL : LinearLayout.VERTICAL);
        LinearLayout.LayoutParams deckLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        deckLp.bottomMargin = dp(14);
        root.addView(topDeck, deckLp);

        // Left Card: Connection & Discovery & Pairing
        LinearLayout cfgCard = new LinearLayout(this);
        cfgCard.setOrientation(LinearLayout.VERTICAL);
        cfgCard.setBackground(box(BG_CARD, 14, BORDER_LIGHT));
        cfgCard.setPadding(dp(14), dp(12), dp(14), dp(12));
        LinearLayout.LayoutParams cfgLp = wide
                ? new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.MATCH_PARENT, 1.4f)
                : new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        if (wide) cfgLp.rightMargin = dp(12);
        else cfgLp.bottomMargin = dp(10);
        topDeck.addView(cfgCard, cfgLp);

        LinearLayout addrRow = new LinearLayout(this);
        addrRow.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams addrRowLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        addrRowLp.bottomMargin = dp(10);
        cfgCard.addView(addrRow, addrRowLp);

        SharedPreferences prefs = getSharedPreferences(ClipCastService.PREFS_NAME, MODE_PRIVATE);
        urlInput = new EditText(this);
        urlInput.setText(prefs.getString(ClipCastService.KEY_SERVER_URL, ClipCastService.DEFAULT_SERVER_URL));
        urlInput.setHint("电脑热点或Wi-Fi地址");
        urlInput.setInputType(InputType.TYPE_TEXT_VARIATION_URI);
        urlInput.setTextColor(TEXT_MAIN);
        urlInput.setHintTextColor(TEXT_MUTED);
        urlInput.setTextSize(14);
        urlInput.setBackground(box(BG_SUBTLE, 10, BORDER_LIGHT));
        urlInput.setPadding(dp(12), dp(8), dp(12), dp(8));
        LinearLayout.LayoutParams urlLp = new LinearLayout.LayoutParams(0, dp(40), 1f);
        urlLp.rightMargin = dp(8);
        addrRow.addView(urlInput, urlLp);

        discoverBtn = new Button(this);
        discoverBtn.setText("自动搜索");
        discoverBtn.setTextSize(13);
        discoverBtn.setTypeface(null, Typeface.BOLD);
        discoverBtn.setTextColor(ACCENT_BLUE);
        discoverBtn.setAllCaps(false);
        discoverBtn.setStateListAnimator(null);
        discoverBtn.setBackground(box(Color.parseColor("#EFF6FF"), 10, Color.parseColor("#BFDBFE")));
        discoverBtn.setOnClickListener(v -> onDiscoverClick());
        addrRow.addView(discoverBtn, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(40)));

        // Optional Pairing Code Row (shown automatically on non-hotspot Wi-Fi when needed)
        pairRow = new LinearLayout(this);
        pairRow.setOrientation(LinearLayout.HORIZONTAL);
        pairRow.setVisibility(View.GONE);
        LinearLayout.LayoutParams prLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        prLp.bottomMargin = dp(10);
        cfgCard.addView(pairRow, prLp);

        pairCodeInput = new EditText(this);
        pairCodeInput.setHint("输入电脑端 6 位配对码");
        pairCodeInput.setInputType(InputType.TYPE_CLASS_NUMBER);
        pairCodeInput.setTextColor(TEXT_MAIN);
        pairCodeInput.setHintTextColor(TEXT_MUTED);
        pairCodeInput.setTextSize(14);
        pairCodeInput.setBackground(box(Color.parseColor("#FFFBEB"), 10, Color.parseColor("#FDE68A")));
        pairCodeInput.setPadding(dp(12), dp(8), dp(12), dp(8));
        LinearLayout.LayoutParams pcLp = new LinearLayout.LayoutParams(0, dp(40), 1f);
        pcLp.rightMargin = dp(8);
        pairRow.addView(pairCodeInput, pcLp);

        pairVerifyBtn = new Button(this);
        pairVerifyBtn.setText("配对并连接");
        pairVerifyBtn.setTextSize(13);
        pairVerifyBtn.setTypeface(null, Typeface.BOLD);
        pairVerifyBtn.setTextColor(Color.WHITE);
        pairVerifyBtn.setAllCaps(false);
        pairVerifyBtn.setStateListAnimator(null);
        pairVerifyBtn.setBackground(box(ACCENT_BLUE, 10, 0));
        pairVerifyBtn.setOnClickListener(v -> onPairVerifyClick());
        pairRow.addView(pairVerifyBtn, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(40)));

        LinearLayout btnRow = new LinearLayout(this);
        btnRow.setOrientation(LinearLayout.HORIZONTAL);
        cfgCard.addView(btnRow);

        toggleBtn = new Button(this);
        toggleBtn.setTextSize(14);
        toggleBtn.setTypeface(null, Typeface.BOLD);
        toggleBtn.setAllCaps(false);
        toggleBtn.setStateListAnimator(null);
        toggleBtn.setOnClickListener(v -> onToggleService());
        LinearLayout.LayoutParams tLp = new LinearLayout.LayoutParams(0, dp(40), 1.15f);
        tLp.rightMargin = dp(8);
        btnRow.addView(toggleBtn, tLp);

        pullBtn = new Button(this);
        pullBtn.setText("拉取电脑最新图");
        pullBtn.setTextSize(13);
        pullBtn.setTypeface(null, Typeface.BOLD);
        pullBtn.setTextColor(TEXT_MAIN);
        pullBtn.setAllCaps(false);
        pullBtn.setStateListAnimator(null);
        pullBtn.setBackground(box(BG_SUBTLE, 10, BORDER_LIGHT));
        pullBtn.setOnClickListener(v -> {
            saveUrl();
            Intent i = new Intent(this, ClipCastService.class).setAction(ClipCastService.ACTION_PULL_LATEST);
            startService(i);
            Toast.makeText(this, "正在拉取电脑最新截图...", Toast.LENGTH_SHORT).show();
        });
        LinearLayout.LayoutParams pLp = new LinearLayout.LayoutParams(0, dp(40), 1f);
        btnRow.addView(pullBtn, pLp);

        // Right Card: Permissions
        LinearLayout permCard = new LinearLayout(this);
        permCard.setOrientation(LinearLayout.VERTICAL);
        permCard.setBackground(box(BG_CARD, 14, BORDER_LIGHT));
        permCard.setPadding(dp(14), dp(12), dp(14), dp(12));
        LinearLayout.LayoutParams permLp = wide
                ? new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.MATCH_PARENT, 1f)
                : new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        topDeck.addView(permCard, permLp);

        TextView permHint = new TextView(this);
        permHint.setText("后台保活、横幅与隐身设置");
        permHint.setTextSize(12);
        permHint.setTypeface(null, Typeface.BOLD);
        permHint.setTextColor(TEXT_MUTED);
        permHint.setPadding(0, 0, 0, dp(8));
        permCard.addView(permHint);

        notifPermBtn = new Button(this);
        notifPermBtn.setAllCaps(false);
        notifPermBtn.setTextSize(12);
        notifPermBtn.setTypeface(null, Typeface.BOLD);
        notifPermBtn.setStateListAnimator(null);
        notifPermBtn.setOnClickListener(v -> onNotifPermClick());
        LinearLayout.LayoutParams npLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(36));
        npLp.bottomMargin = dp(8);
        permCard.addView(notifPermBtn, npLp);

        batteryBtn = new Button(this);
        batteryBtn.setAllCaps(false);
        batteryBtn.setTextSize(12);
        batteryBtn.setTypeface(null, Typeface.BOLD);
        batteryBtn.setStateListAnimator(null);
        batteryBtn.setOnClickListener(v -> onBatteryClick());
        LinearLayout.LayoutParams btLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(36));
        btLp.bottomMargin = dp(8);
        permCard.addView(batteryBtn, btLp);

        LinearLayout hideRow = new LinearLayout(this);
        hideRow.setOrientation(LinearLayout.HORIZONTAL);
        permCard.addView(hideRow, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        hideRecentsBtn = new Button(this);
        hideRecentsBtn.setAllCaps(false);
        hideRecentsBtn.setTextSize(12);
        hideRecentsBtn.setTypeface(null, Typeface.BOLD);
        hideRecentsBtn.setStateListAnimator(null);
        hideRecentsBtn.setOnClickListener(v -> onToggleHideInRecents());
        LinearLayout.LayoutParams hrLp = new LinearLayout.LayoutParams(0, dp(36), 1.6f);
        hrLp.rightMargin = dp(6);
        hideRow.addView(hideRecentsBtn, hrLp);

        hideNowBtn = new Button(this);
        hideNowBtn.setText("退到后台");
        hideNowBtn.setAllCaps(false);
        hideNowBtn.setTextSize(12);
        hideNowBtn.setTypeface(null, Typeface.BOLD);
        hideNowBtn.setTextColor(TEXT_MAIN);
        hideNowBtn.setStateListAnimator(null);
        hideNowBtn.setBackground(box(BG_SUBTLE, 10, BORDER_LIGHT));
        hideNowBtn.setOnClickListener(v -> onMoveToBackground());
        hideRow.addView(hideNowBtn, new LinearLayout.LayoutParams(0, dp(36), 1f));

        // Gallery Header Row
        LinearLayout galleryHeader = new LinearLayout(this);
        galleryHeader.setOrientation(LinearLayout.HORIZONTAL);
        galleryHeader.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams ghLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        ghLp.bottomMargin = dp(10);
        root.addView(galleryHeader, ghLp);

        galleryTitle = new TextView(this);
        galleryTitle.setText("已收到的电脑截图（自动持久化保存 · 点击看大图）");
        galleryTitle.setTextSize(14);
        galleryTitle.setTypeface(null, Typeface.BOLD);
        galleryTitle.setTextColor(TEXT_MAIN);
        galleryHeader.addView(galleryTitle, new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        clearHistoryBtn = new Button(this);
        clearHistoryBtn.setText("清空记录");
        clearHistoryBtn.setTextSize(11);
        clearHistoryBtn.setTextColor(TEXT_MUTED);
        clearHistoryBtn.setAllCaps(false);
        clearHistoryBtn.setStateListAnimator(null);
        clearHistoryBtn.setPadding(dp(10), 0, dp(10), 0);
        clearHistoryBtn.setBackground(box(BG_CARD, 8, BORDER_LIGHT));
        clearHistoryBtn.setOnClickListener(v -> onClearHistoryClick());
        galleryHeader.addView(clearHistoryBtn, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(28)));

        recentContainer = new LinearLayout(this);
        recentContainer.setOrientation(LinearLayout.VERTICAL);
        root.addView(recentContainer);

        setContentView(scroll);
    }

    private void saveUrl() {
        String u = urlInput.getText().toString().trim();
        if (u.isEmpty()) u = ClipCastService.DEFAULT_SERVER_URL;
        while (u.endsWith("/")) u = u.substring(0, u.length() - 1);
        urlInput.setText(u);
        getSharedPreferences(ClipCastService.PREFS_NAME, MODE_PRIVATE)
                .edit()
                .putString(ClipCastService.KEY_SERVER_URL, u)
                .apply();
    }

    private void onDiscoverClick() {
        discoverBtn.setEnabled(false);
        discoverBtn.setText("搜索中...");
        String cur = urlInput.getText().toString().trim();
        new Thread(() -> {
            ClipCastService.DiscoveryResult res = ClipCastService.discoverServer(this, cur);
            runOnUiThread(() -> {
                discoverBtn.setEnabled(true);
                discoverBtn.setText("自动搜索");
                if (res.found) {
                    urlInput.setText(res.url);
                    saveUrl();
                    Toast.makeText(this, res.message, Toast.LENGTH_SHORT).show();
                    if (res.requiresPair && !res.authorized) {
                        showPairRow = true;
                        ClipCastService.needsPair = true;
                        refreshUi();
                        Toast.makeText(this, "当前处于同 Wi-Fi 环境，请输入电脑端 6 位配对码", Toast.LENGTH_LONG).show();
                    } else {
                        showPairRow = false;
                        ClipCastService.needsPair = false;
                        if (!ClipCastService.isRunning) {
                            startForegroundService(new Intent(this, ClipCastService.class).setAction(ClipCastService.ACTION_START));
                        } else {
                            refreshUi();
                        }
                    }
                } else {
                    Toast.makeText(this, res.message, Toast.LENGTH_LONG).show();
                }
            });
        }).start();
    }

    private void onPairVerifyClick() {
        saveUrl();
        String baseUrl = urlInput.getText().toString().trim();
        String code = pairCodeInput.getText().toString().trim();
        if (code.length() < 4) {
            Toast.makeText(this, "请输入电脑显示的 6 位配对码", Toast.LENGTH_SHORT).show();
            return;
        }
        pairVerifyBtn.setEnabled(false);
        pairVerifyBtn.setText("验证中...");
        new Thread(() -> {
            String[] res = ClipCastService.pairWithServer(this, baseUrl, code);
            runOnUiThread(() -> {
                pairVerifyBtn.setEnabled(true);
                pairVerifyBtn.setText("配对并连接");
                Toast.makeText(this, res[1], Toast.LENGTH_SHORT).show();
                if ("ok".equals(res[0])) {
                    showPairRow = false;
                    pairCodeInput.setText("");
                    if (ClipCastService.isRunning) {
                        startService(new Intent(this, ClipCastService.class).setAction(ClipCastService.ACTION_STOP));
                    }
                    startForegroundService(new Intent(this, ClipCastService.class).setAction(ClipCastService.ACTION_START));
                }
                refreshUi();
            });
        }).start();
    }

    private void onToggleService() {
        saveUrl();
        if (ClipCastService.isRunning) {
            startService(new Intent(this, ClipCastService.class).setAction(ClipCastService.ACTION_STOP));
        } else {
            startForegroundService(new Intent(this, ClipCastService.class).setAction(ClipCastService.ACTION_START));
        }
    }

    private void requestNotifPermIfNeeded() {
        if (Build.VERSION.SDK_INT >= 33) {
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIF_PERM);
            }
        }
    }

    private void onNotifPermClick() {
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIF_PERM);
        } else {
            startActivity(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                    .putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName()));
        }
    }

    private void onBatteryClick() {
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        if (pm != null && !pm.isIgnoringBatteryOptimizations(getPackageName())) {
            startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS)
                    .setData(Uri.parse("package:" + getPackageName())));
        } else {
            startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS)
                    .setData(Uri.parse("package:" + getPackageName())));
        }
    }

    private boolean isHideInRecentsEnabled() {
        return getSharedPreferences(ClipCastService.PREFS_NAME, MODE_PRIVATE)
                .getBoolean(ClipCastService.KEY_HIDE_IN_RECENTS, false);
    }

    private void applyExcludeFromRecents() {
        boolean hide = isHideInRecentsEnabled();
        try {
            ActivityManager am = (ActivityManager) getSystemService(ACTIVITY_SERVICE);
            if (am != null) {
                List<ActivityManager.AppTask> tasks = am.getAppTasks();
                if (tasks != null) {
                    for (ActivityManager.AppTask task : tasks) {
                        task.setExcludeFromRecents(hide);
                    }
                }
            }
        } catch (Throwable ignored) {
        }
    }

    private void onToggleHideInRecents() {
        boolean next = !isHideInRecentsEnabled();
        getSharedPreferences(ClipCastService.PREFS_NAME, MODE_PRIVATE)
                .edit()
                .putBoolean(ClipCastService.KEY_HIDE_IN_RECENTS, next)
                .apply();
        applyExcludeFromRecents();
        refreshUi();
        if (next) {
            Toast.makeText(this, "已开启后台隐藏：切出后最近任务不显示卡片，点桌面图标或通知条可返回", Toast.LENGTH_LONG).show();
        } else {
            Toast.makeText(this, "已关闭后台隐藏：将正常显示在最近任务列表中", Toast.LENGTH_SHORT).show();
        }
    }

    private void onMoveToBackground() {
        if (!ClipCastService.isRunning) {
            saveUrl();
            startForegroundService(new Intent(this, ClipCastService.class).setAction(ClipCastService.ACTION_START));
            Toast.makeText(this, "已自动开启后台接收并退入后台运行", Toast.LENGTH_SHORT).show();
        } else {
            Toast.makeText(this, isHideInRecentsEnabled() ? "已在后台隐身运行中" : "已退到后台继续接收", Toast.LENGTH_SHORT).show();
        }
        applyExcludeFromRecents();
        moveTaskToBack(true);
    }

    private void onClearHistoryClick() {
        new AlertDialog.Builder(this)
                .setTitle("清空历史记录？")
                .setMessage("仅清除 ClipCast 列表中的记录，已存入系统相册 Pictures/ClipCast 的截图文件不会被删除。")
                .setPositiveButton("清空列表", (d, w) -> {
                    ShotHistoryManager.clearHistory(this, () -> {
                        lastRenderedGallerySig = "";
                        refreshUi();
                        Toast.makeText(this, "已清空列表显示", Toast.LENGTH_SHORT).show();
                    });
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void openInGallery(Uri uri) {
        try {
            Intent view = new Intent(Intent.ACTION_VIEW)
                    .setDataAndType(uri, "image/png")
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            startActivity(view);
        } catch (Throwable e) {
            Toast.makeText(this, "无法打开图片，可能已从系统相册删除", Toast.LENGTH_SHORT).show();
        }
    }

    private void shareImage(Uri uri) {
        try {
            Intent share = new Intent(Intent.ACTION_SEND)
                    .setType("image/png")
                    .putExtra(Intent.EXTRA_STREAM, uri)
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            startActivity(Intent.createChooser(share, "发送截图到其他软件"));
        } catch (Throwable e) {
            Toast.makeText(this, "无法分享图片，可能已从系统相册删除", Toast.LENGTH_SHORT).show();
        }
    }

    private void showFullscreenPreview(ClipCastService.SavedRecord rec) {
        Dialog dlg = new Dialog(this, android.R.style.Theme_Black_NoTitleBar_Fullscreen);
        LinearLayout wrap = new LinearLayout(this);
        wrap.setOrientation(LinearLayout.VERTICAL);
        wrap.setBackgroundColor(Color.parseColor("#0B0F14"));
        wrap.setPadding(dp(14), dp(14), dp(14), dp(14));

        LinearLayout top = new LinearLayout(this);
        top.setOrientation(LinearLayout.HORIZONTAL);
        top.setGravity(Gravity.CENTER_VERTICAL);
        wrap.addView(top);

        TextView infoTxt = new TextView(this);
        infoTxt.setText(rec.info + " · 双击/双指缩放");
        infoTxt.setTextColor(Color.parseColor("#CBD5E1"));
        infoTxt.setTextSize(13);
        top.addView(infoTxt, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        Button galleryBtn = new Button(this);
        galleryBtn.setText("相册打开");
        galleryBtn.setTextColor(Color.WHITE);
        galleryBtn.setTextSize(13);
        galleryBtn.setAllCaps(false);
        galleryBtn.setBackground(box(Color.parseColor("#1E293B"), 8, Color.parseColor("#334155")));
        galleryBtn.setOnClickListener(v -> openInGallery(rec.uri));
        LinearLayout.LayoutParams gLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(36));
        gLp.rightMargin = dp(8);
        top.addView(galleryBtn, gLp);

        Button shareBtn = new Button(this);
        shareBtn.setText("分享");
        shareBtn.setTextColor(Color.WHITE);
        shareBtn.setTextSize(13);
        shareBtn.setAllCaps(false);
        shareBtn.setBackground(box(ACCENT_BLUE, 8, 0));
        shareBtn.setOnClickListener(v -> shareImage(rec.uri));
        LinearLayout.LayoutParams sLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(36));
        sLp.rightMargin = dp(8);
        top.addView(shareBtn, sLp);

        Button closeBtn = new Button(this);
        closeBtn.setText("关闭");
        closeBtn.setTextColor(Color.WHITE);
        closeBtn.setTextSize(13);
        closeBtn.setAllCaps(false);
        closeBtn.setBackground(box(Color.parseColor("#334155"), 8, 0));
        closeBtn.setOnClickListener(v -> dlg.dismiss());
        top.addView(closeBtn, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(36)));

        ZoomImageView fullImg = new ZoomImageView(this);
        ShotHistoryManager.loadFullBitmap(this, rec, (bmp, isFullRes) -> {
            if (dlg.isShowing() && bmp != null && !bmp.isRecycled()) {
                fullImg.setBitmapSmooth(bmp);
                if (isFullRes) {
                    infoTxt.setText(rec.info + " · 原图高清 (双击/双指缩放)");
                }
            }
        });
        LinearLayout.LayoutParams imgLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f);
        imgLp.topMargin = dp(10);
        wrap.addView(fullImg, imgLp);

        dlg.setContentView(wrap);
        dlg.show();
    }

    private View buildShotCard(ClipCastService.SavedRecord rec) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(box(BG_CARD, 14, BORDER_LIGHT));
        card.setPadding(dp(10), dp(10), dp(10), dp(10));

        FrameLayout imgWrap = new FrameLayout(this);
        imgWrap.setBackground(box(BG_SUBTLE, 10, BORDER_LIGHT));
        applyRoundOutline(imgWrap, 10);

        ImageView iv = new ImageView(this);
        iv.setScaleType(ImageView.ScaleType.FIT_CENTER);
        ShotHistoryManager.bindThumbnail(this, rec, iv);
        iv.setOnClickListener(v -> showFullscreenPreview(rec));
        imgWrap.addView(iv, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(195)));
        card.addView(imgWrap, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(195)));

        LinearLayout footer = new LinearLayout(this);
        footer.setOrientation(LinearLayout.HORIZONTAL);
        footer.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams fLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        fLp.topMargin = dp(8);
        card.addView(footer, fLp);

        TextView meta = new TextView(this);
        meta.setText(rec.info);
        meta.setTextSize(12);
        meta.setTextColor(TEXT_MUTED);
        footer.addView(meta, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        Button shareBtn = new Button(this);
        shareBtn.setText("分享");
        shareBtn.setTextSize(11);
        shareBtn.setTextColor(ACCENT_BLUE);
        shareBtn.setAllCaps(false);
        shareBtn.setStateListAnimator(null);
        shareBtn.setPadding(dp(10), 0, dp(10), 0);
        shareBtn.setBackground(box(Color.parseColor("#EFF6FF"), 8, Color.parseColor("#BFDBFE")));
        shareBtn.setOnClickListener(v -> shareImage(rec.uri));
        LinearLayout.LayoutParams sbLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(30));
        sbLp.rightMargin = dp(6);
        footer.addView(shareBtn, sbLp);

        Button openBtn = new Button(this);
        openBtn.setText("相册");
        openBtn.setTextSize(11);
        openBtn.setTextColor(TEXT_MAIN);
        openBtn.setAllCaps(false);
        openBtn.setStateListAnimator(null);
        openBtn.setPadding(dp(10), 0, dp(10), 0);
        openBtn.setBackground(box(BG_SUBTLE, 8, BORDER_LIGHT));
        openBtn.setOnClickListener(v -> openInGallery(rec.uri));
        footer.addView(openBtn, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(30)));

        return card;
    }

    private void refreshUi() {
        pairRow.setVisibility((showPairRow || ClipCastService.needsPair) ? View.VISIBLE : View.GONE);

        boolean running = ClipCastService.isRunning;
        boolean connected = ClipCastService.isConnected;
        if (!running) {
            statusPill.setText("○ 未启动");
            statusPill.setTextColor(TEXT_MUTED);
            statusPill.setBackground(box(BG_SUBTLE, 99, BORDER_LIGHT));
            toggleBtn.setText("开启后台自动接收");
            toggleBtn.setTextColor(Color.WHITE);
            toggleBtn.setBackground(box(ACCENT_BLUE, 10, 0));
        } else if (ClipCastService.needsPair) {
            statusPill.setText("● 需要配对");
            statusPill.setTextColor(Color.parseColor("#B45309"));
            statusPill.setBackground(box(Color.parseColor("#FEF3C7"), 99, Color.parseColor("#FDE68A")));
            toggleBtn.setText("停止接收");
            toggleBtn.setTextColor(Color.parseColor("#DC2626"));
            toggleBtn.setBackground(box(Color.parseColor("#FEE2E2"), 10, Color.parseColor("#FECACA")));
        } else if (connected && ClipCastService.pausedByPc) {
            statusPill.setText("⏸ 电脑已暂停本机");
            statusPill.setTextColor(Color.parseColor("#B45309"));
            statusPill.setBackground(box(Color.parseColor("#FEF3C7"), 99, Color.parseColor("#FDE68A")));
            toggleBtn.setText("停止接收");
            toggleBtn.setTextColor(Color.parseColor("#DC2626"));
            toggleBtn.setBackground(box(Color.parseColor("#FEE2E2"), 10, Color.parseColor("#FECACA")));
        } else if (connected) {
            statusPill.setText("● 已连接电脑");
            statusPill.setTextColor(Color.parseColor("#15803D"));
            statusPill.setBackground(box(Color.parseColor("#DCFCE7"), 99, Color.parseColor("#BBF7D0")));
            toggleBtn.setText("停止接收");
            toggleBtn.setTextColor(Color.parseColor("#DC2626"));
            toggleBtn.setBackground(box(Color.parseColor("#FEE2E2"), 10, Color.parseColor("#FECACA")));
        } else {
            statusPill.setText("● 正在重连");
            statusPill.setTextColor(Color.parseColor("#B45309"));
            statusPill.setBackground(box(Color.parseColor("#FEF3C7"), 99, Color.parseColor("#FDE68A")));
            toggleBtn.setText("停止接收");
            toggleBtn.setTextColor(Color.parseColor("#DC2626"));
            toggleBtn.setBackground(box(Color.parseColor("#FEE2E2"), 10, Color.parseColor("#FECACA")));
        }
        statusDetail.setText(ClipCastService.statusText);

        boolean notifOk = Build.VERSION.SDK_INT < 33
                || checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED;
        notifPermBtn.setText(notifOk ? "✓ 通知横幅权限已开启" : "! 点此开启通知弹窗权限");
        notifPermBtn.setTextColor(Color.parseColor(notifOk ? "#15803D" : "#B45309"));
        notifPermBtn.setBackground(box(
                Color.parseColor(notifOk ? "#ECFDF5" : "#FFFBEB"),
                10,
                Color.parseColor(notifOk ? "#A7F3D0" : "#FDE68A")
        ));

        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        boolean batOk = pm != null && pm.isIgnoringBatteryOptimizations(getPackageName());
        batteryBtn.setText(batOk ? "✓ 电池白名单已豁免" : "! 点此关闭电池优化 (防杀后台)");
        batteryBtn.setTextColor(Color.parseColor(batOk ? "#15803D" : "#B45309"));
        batteryBtn.setBackground(box(
                Color.parseColor(batOk ? "#ECFDF5" : "#FFFBEB"),
                10,
                Color.parseColor(batOk ? "#A7F3D0" : "#FDE68A")
        ));

        boolean hideRecents = isHideInRecentsEnabled();
        hideRecentsBtn.setText(hideRecents ? "✓ 后台隐藏卡片：开启" : "○ 后台隐藏卡片：关闭");
        hideRecentsBtn.setTextColor(Color.parseColor(hideRecents ? "#15803D" : "#475569"));
        hideRecentsBtn.setBackground(box(
                Color.parseColor(hideRecents ? "#ECFDF5" : "#F1F5F9"),
                10,
                Color.parseColor(hideRecents ? "#A7F3D0" : "#E2E8F0")
        ));

        List<ClipCastService.SavedRecord> list;
        synchronized (ClipCastService.recentSaved) {
            list = List.copyOf(ClipCastService.recentSaved);
        }
        clearHistoryBtn.setVisibility(list.isEmpty() ? View.GONE : View.VISIBLE);
        galleryTitle.setText(list.isEmpty()
                ? "已收到的电脑截图（自动存相册 Pictures/ClipCast）"
                : "已收到的电脑截图（共 " + list.size() + " 张 · 重启不丢失）");

        int sw = getResources().getConfiguration().screenWidthDp;
        int cols = sw >= 900 ? 3 : (sw >= 560 ? 2 : 1);
        String sig = list.size() + ":" + (list.isEmpty() ? "empty" : (list.get(0).id + "@" + list.get(0).savedAt)) + ":" + cols;
        if (sig.equals(lastRenderedGallerySig)) {
            return;
        }
        lastRenderedGallerySig = sig;
        recentContainer.removeAllViews();

        if (list.isEmpty()) {
            LinearLayout emptyCard = new LinearLayout(this);
            emptyCard.setOrientation(LinearLayout.VERTICAL);
            emptyCard.setGravity(Gravity.CENTER);
            emptyCard.setBackground(box(BG_CARD, 14, BORDER_LIGHT));
            emptyCard.setPadding(dp(24), dp(36), dp(24), dp(36));

            TextView empty = new TextView(this);
            empty.setText("暂未收到新截图\n在电脑按 PixPin 或 Win+Shift+S 截图后，图片会直接显示在这里并永久留存历史。");
            empty.setGravity(Gravity.CENTER);
            empty.setTextSize(13);
            empty.setTextColor(TEXT_MUTED);
            emptyCard.addView(empty);
            recentContainer.addView(emptyCard);
            return;
        }

        for (int i = 0; i < list.size(); i += cols) {
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            LinearLayout.LayoutParams rLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            rLp.bottomMargin = dp(12);
            recentContainer.addView(row, rLp);

            for (int c = 0; c < cols; c++) {
                int idx = i + c;
                LinearLayout.LayoutParams cLp = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
                if (c < cols - 1) cLp.rightMargin = dp(12);

                if (idx < list.size()) {
                    row.addView(buildShotCard(list.get(idx)), cLp);
                } else {
                    row.addView(new View(this), cLp);
                }
            }
        }
    }
}
