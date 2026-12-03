package com.clipcast.pad;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.DhcpInfo;
import android.net.Uri;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Environment;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.MediaStore;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;

public class ClipCastService extends Service {
    public static final String ACTION_START = "com.clipcast.pad.START";
    public static final String ACTION_STOP = "com.clipcast.pad.STOP";
    public static final String ACTION_PULL_LATEST = "com.clipcast.pad.PULL_LATEST";

    public static final String PREFS_NAME = "clipcast_prefs";
    public static final String KEY_SERVER_URL = "server_url";
    public static final String KEY_AUTH_TOKEN = "auth_token";
    public static final String KEY_DEVICE_ID = "device_id";
    public static final String KEY_HIDE_IN_RECENTS = "hide_in_recents";
    public static final String DEFAULT_SERVER_URL = "http://192.168.137.1:18371";
    private static final int DISCOVERY_PORT = 18372;

    private static final String CHANNEL_SERVICE_ID = "clipcast_service";
    private static final String CHANNEL_SHOT_ID = "clipcast_shots";
    private static final int SERVICE_NOTIF_ID = 1001;

    public interface StateListener {
        void onStateChanged();
    }

    public static class SavedRecord {
        public final String id;
        public final String info;
        public final Uri uri;
        public final long savedAt;

        public SavedRecord(String id, String info, Uri uri, long savedAt) {
            this.id = id;
            this.info = info;
            this.uri = uri;
            this.savedAt = savedAt;
        }
    }

    public static class DiscoveryResult {
        public final boolean found;
        public final String url;
        public final String hostName;
        public final boolean requiresPair;
        public final boolean authorized;
        public final String message;

        public DiscoveryResult(boolean found, String url, String hostName, boolean requiresPair, boolean authorized, String message) {
            this.found = found;
            this.url = url;
            this.hostName = hostName;
            this.requiresPair = requiresPair;
            this.authorized = authorized;
            this.message = message;
        }
    }

    public static volatile boolean isRunning = false;
    public static volatile boolean isConnected = false;
    public static volatile boolean needsPair = false;
    public static volatile boolean pausedByPc = false;
    public static volatile String statusText = "未启动后台服务";
    public static final List<SavedRecord> recentSaved = Collections.synchronizedList(new ArrayList<>());
    public static final Set<String> seenIds = Collections.synchronizedSet(new HashSet<>());
    private static volatile StateListener listener = null;

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private volatile boolean stopRequested = false;
    private Thread workerThread = null;
    private HttpURLConnection activeConn = null;
    private PowerManager.WakeLock wakeLock = null;
    private WifiManager.WifiLock wifiLock = null;
    private int shotNotifSeq = 2000;

    public static void setListener(StateListener l) {
        listener = l;
    }

    private void notifyUi() {
        StateListener l = listener;
        if (l != null) {
            mainHandler.post(l::onStateChanged);
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        createNotificationChannels();
        ShotHistoryManager.loadIfNeeded(this, seenIds, this::notifyUi);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent != null ? intent.getAction() : ACTION_START;
        if (ACTION_STOP.equals(action)) {
            stopEverything();
            return START_NOT_STICKY;
        }

        if (ACTION_PULL_LATEST.equals(action)) {
            new Thread(() -> pullLatestOnce(getServerUrl(), getAuthToken())).start();
            return START_STICKY;
        }

        isRunning = true;
        stopRequested = false;
        needsPair = false;
        statusText = "正在连接电脑端...";
        Notification notif = buildServiceNotification("正在连接电脑端...", false);
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(SERVICE_NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        } else {
            startForeground(SERVICE_NOTIF_ID, notif);
        }
        acquireLocks();
        startWorkerIfNeeded();
        notifyUi();
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        stopRequested = true;
        isRunning = false;
        isConnected = false;
        statusText = "后台服务已停止";
        closeActiveConn();
        releaseLocks();
        notifyUi();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private String getServerUrl() {
        SharedPreferences prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE);
        String url = prefs.getString(KEY_SERVER_URL, DEFAULT_SERVER_URL);
        if (url == null || url.trim().isEmpty()) return DEFAULT_SERVER_URL;
        url = url.trim();
        while (url.endsWith("/")) {
            url = url.substring(0, url.length() - 1);
        }
        return url;
    }

    private String getAuthToken() {
        return getSharedPreferences(PREFS_NAME, MODE_PRIVATE).getString(KEY_AUTH_TOKEN, "");
    }

    private String getOrCreateClientId() {
        SharedPreferences prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE);
        String id = prefs.getString(KEY_DEVICE_ID, "");
        if (id == null || id.isEmpty()) {
            id = UUID.randomUUID().toString().replace("-", "").substring(0, 12);
            prefs.edit().putString(KEY_DEVICE_ID, id).apply();
        }
        return id;
    }

    private static String getFriendlyDeviceName() {
        String brand = Build.MANUFACTURER != null ? Build.MANUFACTURER.trim() : "";
        String model = Build.MODEL != null ? Build.MODEL.trim() : "";
        if (model.isEmpty()) return brand.isEmpty() ? "Android 设备" : brand;
        if (brand.isEmpty() || model.toLowerCase().contains(brand.toLowerCase())) return model;
        return brand + " " + model;
    }

    private void stopEverything() {
        stopRequested = true;
        isRunning = false;
        isConnected = false;
        statusText = "已手动停止";
        closeActiveConn();
        notifyUi();
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    private void closeActiveConn() {
        HttpURLConnection conn = activeConn;
        activeConn = null;
        if (conn != null) {
            try {
                conn.disconnect();
            } catch (Exception ignored) {
            }
        }
    }

    private void acquireLocks() {
        try {
            if (wakeLock == null) {
                PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
                if (pm != null) {
                    wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "ClipCastPad::WakeLock");
                    wakeLock.setReferenceCounted(false);
                }
            }
            if (wakeLock != null && !wakeLock.isHeld()) {
                wakeLock.acquire();
            }
            if (wifiLock == null) {
                WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
                if (wm != null) {
                    int mode = Build.VERSION.SDK_INT >= 29
                            ? WifiManager.WIFI_MODE_FULL_LOW_LATENCY
                            : WifiManager.WIFI_MODE_FULL_HIGH_PERF;
                    wifiLock = wm.createWifiLock(mode, "ClipCastPad::WifiLock");
                    wifiLock.setReferenceCounted(false);
                }
            }
            if (wifiLock != null && !wifiLock.isHeld()) {
                wifiLock.acquire();
            }
        } catch (Exception ignored) {
        }
    }

    private void releaseLocks() {
        try {
            if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
        } catch (Exception ignored) {
        }
        try {
            if (wifiLock != null && wifiLock.isHeld()) wifiLock.release();
        } catch (Exception ignored) {
        }
    }

    private static HttpURLConnection openAuthedConn(String fullUrl, String token, int connectMs, int readMs) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(fullUrl).openConnection();
        conn.setConnectTimeout(connectMs);
        conn.setReadTimeout(readMs);
        if (token != null && !token.isEmpty()) {
            conn.setRequestProperty("X-ClipCast-Token", token);
        }
        return conn;
    }

    public static DiscoveryResult discoverServer(Context ctx, String currentUrl) {
        Set<String> candidateUrls = new LinkedHashSet<>();
        String discoveredHost = "";

        try (DatagramSocket sock = new DatagramSocket()) {
            sock.setBroadcast(true);
            sock.setSoTimeout(1600);
            byte[] req = "CLIPCAST_DISCOVER".getBytes(StandardCharsets.UTF_8);

            List<InetAddress> targets = new ArrayList<>();
            targets.add(InetAddress.getByName("255.255.255.255"));
            targets.add(InetAddress.getByName("192.168.137.1"));
            try {
                WifiManager wm = (WifiManager) ctx.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
                if (wm != null) {
                    DhcpInfo dhcp = wm.getDhcpInfo();
                    if (dhcp != null && dhcp.ipAddress != 0) {
                        int bcast = (dhcp.ipAddress & dhcp.netmask) | ~dhcp.netmask;
                        byte[] quads = new byte[]{
                                (byte) (bcast & 0xFF),
                                (byte) ((bcast >> 8) & 0xFF),
                                (byte) ((bcast >> 16) & 0xFF),
                                (byte) ((bcast >> 24) & 0xFF)
                        };
                        targets.add(InetAddress.getByAddress(quads));
                    }
                }
            } catch (Exception ignored) {
            }

            for (InetAddress addr : targets) {
                try {
                    sock.send(new DatagramPacket(req, req.length, addr, DISCOVERY_PORT));
                } catch (Exception ignored) {
                }
            }

            byte[] buf = new byte[4096];
            long deadline = System.currentTimeMillis() + 1600;
            while (System.currentTimeMillis() < deadline) {
                try {
                    DatagramPacket pkt = new DatagramPacket(buf, buf.length);
                    sock.receive(pkt);
                    String raw = new String(pkt.getData(), 0, pkt.getLength(), StandardCharsets.UTF_8);
                    JSONObject obj = new JSONObject(raw);
                    if ("ClipCast".equals(obj.optString("service"))) {
                        int port = obj.optInt("port", 18371);
                        discoveredHost = obj.optString("host", "");
                        String prefIp = obj.optString("preferred_ip", "");
                        if (!prefIp.isEmpty()) {
                            candidateUrls.add("http://" + prefIp + ":" + port);
                        }
                        JSONArray ips = obj.optJSONArray("ips");
                        if (ips != null) {
                            for (int i = 0; i < ips.length(); i++) {
                                String ip = ips.optString(i, "");
                                if (!ip.isEmpty()) candidateUrls.add("http://" + ip + ":" + port);
                            }
                        }
                        break;
                    }
                } catch (Exception e) {
                    break;
                }
            }
        } catch (Exception ignored) {
        }

        if (currentUrl != null && !currentUrl.trim().isEmpty()) {
            candidateUrls.add(currentUrl.trim());
        }
        candidateUrls.add(DEFAULT_SERVER_URL);

        String savedToken = ctx.getSharedPreferences(PREFS_NAME, MODE_PRIVATE).getString(KEY_AUTH_TOKEN, "");
        for (String url : candidateUrls) {
            HttpURLConnection conn = null;
            try {
                conn = openAuthedConn(url + "/api/ping", savedToken, 1200, 1500);
                if (conn.getResponseCode() == 200) {
                    JSONObject ping = new JSONObject(readAllUtf8(conn.getInputStream()));
                    if ("ClipCast".equals(ping.optString("service"))) {
                        String host = ping.optString("host", discoveredHost);
                        boolean reqPair = ping.optBoolean("requires_pair", false);
                        boolean authed = ping.optBoolean("authorized", !reqPair);
                        return new DiscoveryResult(true, url, host, reqPair, authed, "已找到电脑: " + (host.isEmpty() ? url : host));
                    }
                }
            } catch (Exception ignored) {
            } finally {
                if (conn != null) conn.disconnect();
            }
        }
        return new DiscoveryResult(
                false,
                "",
                "",
                false,
                false,
                "未搜到电脑服务。若当前连接的是校园网，网络可能开启了终端隔离，请改用电脑热点或检查防火墙。"
        );
    }

    public static String[] pairWithServer(Context ctx, String baseUrl, String code) {
        HttpURLConnection conn = null;
        try {
            conn = (HttpURLConnection) new URL(baseUrl + "/api/pair").openConnection();
            conn.setRequestMethod("POST");
            conn.setConnectTimeout(3000);
            conn.setReadTimeout(4000);
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            JSONObject body = new JSONObject();
            body.put("code", code.trim());
            try (OutputStream os = conn.getOutputStream()) {
                os.write(body.toString().getBytes(StandardCharsets.UTF_8));
            }
            int status = conn.getResponseCode();
            InputStream stream = status >= 400 ? conn.getErrorStream() : conn.getInputStream();
            String respStr = stream != null ? readAllUtf8(stream) : "{}";
            JSONObject res = new JSONObject(respStr);
            if (status == 200 && res.optBoolean("ok")) {
                String token = res.optString("token", "");
                ctx.getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                        .edit()
                        .putString(KEY_SERVER_URL, baseUrl)
                        .putString(KEY_AUTH_TOKEN, token)
                        .apply();
                needsPair = false;
                return new String[]{"ok", "配对成功，已保存安全凭据"};
            }
            return new String[]{"err", res.optString("message", "配对失败 (HTTP " + status + ")")};
        } catch (Exception e) {
            return new String[]{"err", "连接失败: " + e.getMessage()};
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private void startWorkerIfNeeded() {
        if (workerThread != null && workerThread.isAlive()) {
            return;
        }
        workerThread = new Thread(() -> {
            seedBaseline(getServerUrl(), getAuthToken());
            int failCount = 0;
            while (!stopRequested) {
                String baseUrl = getServerUrl();
                String token = getAuthToken();
                try {
                    failCount = 0;
                    runSseLoop(baseUrl, token);
                } catch (SecurityException authErr) {
                    isConnected = false;
                    needsPair = true;
                    pausedByPc = false;
                    statusText = "同 Wi-Fi 环境需要输入 6 位配对码";
                    updateServiceNotification("等待配对验证后开始接收", false);
                    notifyUi();
                    try {
                        Thread.sleep(4000);
                    } catch (InterruptedException ignored) {
                        break;
                    }
                    continue;
                } catch (Exception e) {
                    if (!stopRequested) {
                        failCount++;
                        isConnected = false;
                        pausedByPc = false;
                        statusText = "连接中断，正在重连 (" + baseUrl + ")";
                        updateServiceNotification(statusText, false);
                        notifyUi();
                        if (failCount >= 2) {
                            DiscoveryResult found = discoverServer(ClipCastService.this, baseUrl);
                            if (found.found && !found.url.isEmpty()) {
                                getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                                        .edit()
                                        .putString(KEY_SERVER_URL, found.url)
                                        .apply();
                                if (found.requiresPair && !found.authorized) {
                                    needsPair = true;
                                    statusText = "发现新网络电脑 (" + found.url.replace("http://", "") + ")，需要配对";
                                    notifyUi();
                                } else {
                                    failCount = 0;
                                    continue;
                                }
                            }
                        }
                    }
                }
                if (!stopRequested) {
                    try {
                        Thread.sleep(2000);
                    } catch (InterruptedException ignored) {
                        break;
                    }
                }
            }
        }, "ClipCast-SSE-Worker");
        workerThread.start();
    }

    private void seedBaseline(String baseUrl, String token) {
        HttpURLConnection conn = null;
        try {
            conn = openAuthedConn(baseUrl + "/api/history", token, 3000, 4000);
            if (conn.getResponseCode() == 200) {
                String body = readAllUtf8(conn.getInputStream());
                JSONObject obj = new JSONObject(body);
                JSONArray items = obj.optJSONArray("items");
                if (items != null) {
                    for (int i = 0; i < items.length(); i++) {
                        JSONObject it = items.optJSONObject(i);
                        if (it != null) {
                            String id = it.optString("id", "");
                            if (!id.isEmpty()) seenIds.add(id);
                        }
                    }
                }
            }
        } catch (Exception ignored) {
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private void pullLatestOnce(String baseUrl, String token) {
        HttpURLConnection conn = null;
        try {
            conn = openAuthedConn(baseUrl + "/api/history", token, 3000, 5000);
            int code = conn.getResponseCode();
            if (code == 401) {
                needsPair = true;
                notifyUi();
                return;
            }
            if (code == 200) {
                JSONObject obj = new JSONObject(readAllUtf8(conn.getInputStream()));
                JSONArray items = obj.optJSONArray("items");
                if (items != null && items.length() > 0) {
                    JSONObject latest = items.getJSONObject(0);
                    handleShotJson(baseUrl, token, latest, true);
                }
            }
        } catch (Exception ignored) {
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private void runSseLoop(String baseUrl, String token) throws Exception {
        String devId = getOrCreateClientId();
        String devName = URLEncoder.encode(getFriendlyDeviceName(), StandardCharsets.UTF_8.name());
        String sseUrl = baseUrl + "/events?client=pad_app&device_id="
                + URLEncoder.encode(devId, StandardCharsets.UTF_8.name())
                + "&device_name=" + devName;
        HttpURLConnection conn = openAuthedConn(sseUrl, token, 4000, 25000);
        activeConn = conn;
        conn.setRequestMethod("GET");
        conn.setRequestProperty("Accept", "text/event-stream");

        int code = conn.getResponseCode();
        if (code == 401) {
            throw new SecurityException("Unauthorized");
        }
        if (code != 200) {
            throw new IllegalStateException("HTTP " + code);
        }

        needsPair = false;
        isConnected = true;
        statusText = "已实时连接电脑 (" + baseUrl.replace("http://", "") + ")";
        updateServiceNotification(statusText, true);
        notifyUi();

        try (BufferedReader reader = new BufferedReader(new InputStreamReader(conn.getInputStream(), StandardCharsets.UTF_8))) {
            String eventName = null;
            StringBuilder dataBuf = new StringBuilder();
            String line;
            while (!stopRequested && (line = reader.readLine()) != null) {
                if (line.isEmpty()) {
                    if ("shot".equals(eventName) && dataBuf.length() > 0) {
                        try {
                            JSONObject shotObj = new JSONObject(dataBuf.toString());
                            handleShotJson(baseUrl, token, shotObj, false);
                        } catch (Exception ignored) {
                        }
                    } else if ("state".equals(eventName) && dataBuf.length() > 0) {
                        try {
                            JSONObject stateObj = new JSONObject(dataBuf.toString());
                            JSONArray pausedArr = stateObj.optJSONArray("paused_device_ids");
                            boolean nowPaused = false;
                            if (pausedArr != null) {
                                for (int i = 0; i < pausedArr.length(); i++) {
                                    if (devId.equals(pausedArr.optString(i))) {
                                        nowPaused = true;
                                        break;
                                    }
                                }
                            }
                            if (nowPaused != pausedByPc) {
                                pausedByPc = nowPaused;
                                statusText = nowPaused
                                        ? "已连接电脑（电脑端已单独暂停向本机推送）"
                                        : "已实时连接电脑 (" + baseUrl.replace("http://", "") + ")";
                                updateServiceNotification(statusText, !nowPaused);
                                notifyUi();
                            }
                        } catch (Exception ignored) {
                        }
                    }
                    eventName = null;
                    dataBuf.setLength(0);
                    continue;
                }
                if (line.startsWith(":")) {
                    continue;
                }
                if (line.startsWith("event:")) {
                    eventName = line.substring(6).trim();
                } else if (line.startsWith("data:")) {
                    if (dataBuf.length() > 0) dataBuf.append('\n');
                    dataBuf.append(line.substring(5).trim());
                }
            }
        } finally {
            closeActiveConn();
        }
    }

    private void handleShotJson(String baseUrl, String token, JSONObject shot, boolean allowDuplicate) {
        String id = shot.optString("id", "");
        String filename = shot.optString("filename", "");
        String shotPath = shot.optString("url", "");
        String ts = shot.optString("ts", "");
        int width = shot.optInt("width", 0);
        int height = shot.optInt("height", 0);
        if (id.isEmpty() || shotPath.isEmpty()) return;
        if (!allowDuplicate && "skipped".equals(shot.optString("push_status", ""))) return;
        if (!allowDuplicate && seenIds.contains(id)) return;
        seenIds.add(id);

        byte[] pngBytes = downloadBytes(baseUrl + shotPath, token);
        if (pngBytes == null || pngBytes.length == 0) return;

        String saveName = filename.isEmpty() ? ("ClipCast_" + id + ".png") : filename;
        Uri savedUri = savePngToGallery(saveName, pngBytes);
        if (savedUri == null) return;

        Bitmap cardPreview = ShotHistoryManager.decodeBytesSmart(pngBytes, 1920, 4_000_000);
        Bitmap notifPreview = decodePreviewBitmap(pngBytes, 960);
        String info = (ts.isEmpty() ? "" : ts + " · ") + width + "×" + height;
        SavedRecord record = new SavedRecord(id, info, savedUri, System.currentTimeMillis());
        ShotHistoryManager.addRecord(this, record, cardPreview != null ? cardPreview : notifPreview);

        showShotNotification(savedUri, width, height, notifPreview);
        notifyUi();
    }

    private byte[] downloadBytes(String fullUrl, String token) {
        HttpURLConnection conn = null;
        try {
            conn = openAuthedConn(fullUrl, token, 4000, 12000);
            if (conn.getResponseCode() != 200) return null;
            try (InputStream is = conn.getInputStream(); ByteArrayOutputStream bos = new ByteArrayOutputStream()) {
                byte[] buf = new byte[16384];
                int n;
                while ((n = is.read(buf)) != -1) {
                    bos.write(buf, 0, n);
                }
                return bos.toByteArray();
            }
        } catch (Exception e) {
            return null;
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private Uri savePngToGallery(String displayName, byte[] pngBytes) {
        ContentResolver resolver = getContentResolver();
        ContentValues values = new ContentValues();
        values.put(MediaStore.Images.Media.DISPLAY_NAME, displayName);
        values.put(MediaStore.Images.Media.MIME_TYPE, "image/png");
        values.put(MediaStore.Images.Media.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/ClipCast");
        values.put(MediaStore.Images.Media.IS_PENDING, 1);

        Uri uri = resolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values);
        if (uri == null) return null;

        try (OutputStream os = resolver.openOutputStream(uri)) {
            if (os == null) return null;
            os.write(pngBytes);
            os.flush();
        } catch (Exception e) {
            resolver.delete(uri, null, null);
            return null;
        }

        ContentValues done = new ContentValues();
        done.put(MediaStore.Images.Media.IS_PENDING, 0);
        resolver.update(uri, done, null, null);
        return uri;
    }

    private static Bitmap decodePreviewBitmap(byte[] data, int maxEdge) {
        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(data, 0, data.length, bounds);
        int sample = 1;
        int w = bounds.outWidth;
        int h = bounds.outHeight;
        while (w / sample > maxEdge || h / sample > maxEdge) {
            sample *= 2;
        }
        BitmapFactory.Options opts = new BitmapFactory.Options();
        opts.inSampleSize = sample;
        return BitmapFactory.decodeByteArray(data, 0, data.length, opts);
    }

    private static String readAllUtf8(InputStream is) throws Exception {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[4096];
        int n;
        while ((n = is.read(buf)) != -1) {
            bos.write(buf, 0, n);
        }
        return bos.toString(StandardCharsets.UTF_8.name());
    }

    private void createNotificationChannels() {
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;

        NotificationChannel serviceCh = new NotificationChannel(
                CHANNEL_SERVICE_ID,
                "后台常驻接收服务",
                NotificationManager.IMPORTANCE_LOW
        );
        serviceCh.setDescription("保持平板切到其他软件时仍可实时收到电脑截图");
        serviceCh.setShowBadge(false);
        nm.createNotificationChannel(serviceCh);

        NotificationChannel shotCh = new NotificationChannel(
                CHANNEL_SHOT_ID,
                "电脑新截图弹窗提醒",
                NotificationManager.IMPORTANCE_HIGH
        );
        shotCh.setDescription("收到电脑新截图并存入相册时弹出横幅提醒");
        shotCh.enableVibration(true);
        nm.createNotificationChannel(shotCh);
    }

    private Notification buildServiceNotification(String text, boolean connected) {
        Intent openIntent = new Intent(this, MainActivity.class);
        PendingIntent openPi = PendingIntent.getActivity(
                this, 0, openIntent,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );

        Intent stopIntent = new Intent(this, ClipCastService.class).setAction(ACTION_STOP);
        PendingIntent stopPi = PendingIntent.getService(
                this, 1, stopIntent,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );

        return new Notification.Builder(this, CHANNEL_SERVICE_ID)
                .setSmallIcon(R.drawable.ic_clipcast)
                .setContentTitle(connected ? "ClipCast 实时接收中" : "ClipCast 等待连接电脑")
                .setContentText(text)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setContentIntent(openPi)
                .addAction(new Notification.Action.Builder(null, "停止接收", stopPi).build())
                .build();
    }

    private void updateServiceNotification(String text, boolean connected) {
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm != null && isRunning) {
            nm.notify(SERVICE_NOTIF_ID, buildServiceNotification(text, connected));
        }
    }

    private void showShotNotification(Uri savedUri, int width, int height, Bitmap preview) {
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;

        Intent viewIntent = new Intent(Intent.ACTION_VIEW)
                .setDataAndType(savedUri, "image/png")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
        PendingIntent viewPi = PendingIntent.getActivity(
                this, shotNotifSeq, viewIntent,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );

        String title = width > 0 ? ("收到电脑截图 (" + width + "×" + height + ")") : "收到新的电脑截图";
        Notification.Builder builder = new Notification.Builder(this, CHANNEL_SHOT_ID)
                .setSmallIcon(R.drawable.ic_clipcast)
                .setContentTitle(title)
                .setContentText("已自动保存至相册 Pictures/ClipCast（点击查看）")
                .setAutoCancel(true)
                .setContentIntent(viewPi);

        if (preview != null) {
            builder.setLargeIcon(preview);
            builder.setStyle(new Notification.BigPictureStyle()
                    .bigPicture(preview)
                    .bigLargeIcon((Bitmap) null));
        }

        shotNotifSeq++;
        nm.notify(shotNotifSeq, builder.build());
    }
}
