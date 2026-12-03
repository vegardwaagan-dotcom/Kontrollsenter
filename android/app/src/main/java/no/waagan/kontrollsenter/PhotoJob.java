package no.waagan.kontrollsenter;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.ContentUris;
import android.content.Context;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.provider.MediaStore;

import org.json.JSONObject;

import java.io.InputStream;
import java.net.URLEncoder;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/** Bildebackup: nye bilder og videoer fra telefonen legges i Felles/Bilder/<år>/<MM Måned> på NAS-en
 *  (gjennom PC-en som sist ble brukt – hjemme eller via Tailscale). Kjører hver time på wifi. */
public class PhotoJob extends JobService {
    static final int JOB_ID = 4711, JOB_NOW = 4712;
    static final String[] MND = {"Januar", "Februar", "Mars", "April", "Mai", "Juni", "Juli", "August", "September",
            "Oktober", "November", "Desember"};
    private volatile boolean stop;

    static SharedPreferences p(Context c) {
        return c.getSharedPreferences("ks_foto", 0);
    }

    static void schedule(Context c) {
        JobScheduler js = c.getSystemService(JobScheduler.class);
        if (js == null) return;
        js.schedule(new JobInfo.Builder(JOB_ID, new ComponentName(c, PhotoJob.class))
                .setPeriodic(60 * 60 * 1000L).setRequiredNetworkType(JobInfo.NETWORK_TYPE_UNMETERED)
                .setPersisted(true).build());
        js.schedule(new JobInfo.Builder(JOB_NOW, new ComponentName(c, PhotoJob.class))      // én gang nå
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_UNMETERED).setOverrideDeadline(60 * 1000L).build());
    }

    static void cancel(Context c) {
        JobScheduler js = c.getSystemService(JobScheduler.class);
        if (js != null) {
            js.cancel(JOB_ID);
            js.cancel(JOB_NOW);
        }
    }

    @Override
    public boolean onStartJob(JobParameters params) {
        if (!p(this).getBoolean("on", false)) return false;
        new Thread(() -> {
            try {
                run(this);
            } finally {
                jobFinished(params, false);
            }
        }).start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        stop = true;
        return true;
    }

    private void run(Context c) {
        SharedPreferences sp = p(c);
        long last = sp.getLong("last", 0);                 // DATE_ADDED (sekunder) for siste sendte fil
        String base, tok;
        try {
            JSONObject t = Net.target(c);
            base = t.getString("base");
            tok = Net.token(c, t.optString("name"));
        } catch (Exception e) {
            sp.edit().putString("msg", "PC-en svarer ikke – prøver igjen senere").apply();
            return;
        }
        String device = (Build.MODEL == null ? "Mobil" : Build.MODEL).replaceAll("[^\\w-]", "");
        int sent = 0, failed = 0;
        Uri files = MediaStore.Files.getContentUri("external");
        String[] cols = {MediaStore.Files.FileColumns._ID, MediaStore.Files.FileColumns.DISPLAY_NAME,
                MediaStore.Files.FileColumns.DATE_ADDED, MediaStore.Files.FileColumns.SIZE,
                MediaStore.Files.FileColumns.MEDIA_TYPE, MediaStore.MediaColumns.DATE_TAKEN};
        String sel = "(" + MediaStore.Files.FileColumns.MEDIA_TYPE + "=? OR " + MediaStore.Files.FileColumns.MEDIA_TYPE
                + "=?) AND " + MediaStore.Files.FileColumns.DATE_ADDED + ">?";
        String[] args = {String.valueOf(MediaStore.Files.FileColumns.MEDIA_TYPE_IMAGE),
                String.valueOf(MediaStore.Files.FileColumns.MEDIA_TYPE_VIDEO), String.valueOf(last)};
        try (Cursor cur = c.getContentResolver().query(files, cols, sel, args,
                MediaStore.Files.FileColumns.DATE_ADDED + " ASC")) {
            if (cur == null) return;
            while (cur.moveToNext() && !stop && sent < 300) {
                long id = cur.getLong(0), added = cur.getLong(2), size = cur.getLong(3), taken = cur.getLong(5);
                String name = cur.getString(1);
                boolean video = cur.getInt(4) == MediaStore.Files.FileColumns.MEDIA_TYPE_VIDEO;
                Uri u = ContentUris.withAppendedId(video ? MediaStore.Video.Media.EXTERNAL_CONTENT_URI
                        : MediaStore.Images.Media.EXTERNAL_CONTENT_URI, id);
                Date when = new Date(taken > 0 ? taken : added * 1000L);
                java.util.Calendar cal = java.util.Calendar.getInstance();
                cal.setTime(when);
                int mo = cal.get(java.util.Calendar.MONTH);
                String folder = "Bilder/" + cal.get(java.util.Calendar.YEAR) + "/" + String.format(Locale.ROOT, "%02d", mo + 1)
                        + " " + MND[mo];                   // samme tidslinje som de sorterte bildene på NAS-en
                try (InputStream in = c.getContentResolver().openInputStream(u)) {
                    if (in == null || size <= 0) continue;
                    String url = base + "/api/nas/upload?share=Felles&mkdirs=1&path=" + URLEncoder.encode(folder, "UTF-8")
                            + "&name=" + URLEncoder.encode(device + "_" + name, "UTF-8");
                    Net.postStream(url, tok, in, size, video ? "video/*" : "image/*", 15000);
                    sent++;
                    sp.edit().putLong("last", added).putLong("count", sp.getLong("count", 0) + 1)
                            .putLong("when", System.currentTimeMillis()).apply();
                } catch (Exception e) {
                    failed++;
                    sp.edit().putString("msg", "Stoppet ved " + name + ": " + e.getMessage()).apply();
                    break;                                    // prøv igjen neste gang (rekkefølgen beholdes)
                }
            }
        } catch (SecurityException e) {
            sp.edit().putString("msg", "Mangler tillatelse til bildene – slå på bildebackup i appen igjen").apply();
            return;
        }
        if (failed == 0) {
            sp.edit().putString("msg", sent > 0 ? sent + " nye bilder/videoer sendt" : "Alt er sendt").apply();
        }
    }
}
