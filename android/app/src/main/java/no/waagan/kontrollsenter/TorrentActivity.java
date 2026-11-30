package no.waagan.kontrollsenter;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.provider.OpenableColumns;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.URLDecoder;

/** «Fullfør handling med Kontrollsenter»: en .torrent-fil eller magnetlenke legges til i nedlastingene på NAS-en
 *  (Transmission) gjennom PC-en som sist ble brukt. */
public class TorrentActivity extends Activity {
    private static final int MAX = 10 * 1024 * 1024;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        Intent i = getIntent();
        String magnet = null;
        Uri file = null;
        if (i != null) {
            Uri d = i.getData();
            if (Intent.ACTION_SEND.equals(i.getAction())) {
                String t = i.getStringExtra(Intent.EXTRA_TEXT);
                if (t != null) {                                   // magnetlenke eller vanlig nedlastingslenke
                    java.util.regex.Matcher m = java.util.regex.Pattern.compile("(magnet:\\?\\S+|https?://\\S+)").matcher(t);
                    if (m.find()) magnet = m.group(1);
                }
                @SuppressWarnings("deprecation")
                Uri s = i.getParcelableExtra(Intent.EXTRA_STREAM);
                if (s != null) file = s;
            } else if (d != null && ("magnet".equalsIgnoreCase(d.getScheme()) || "http".equalsIgnoreCase(d.getScheme())
                    || "https".equalsIgnoreCase(d.getScheme()))) {
                magnet = d.toString();                    // lenke: NAS-en henter den selv
            } else if (d != null) {
                file = d;
            }
        }
        if (magnet == null && file == null) {
            done("Fant ingen torrent å legge til");
            return;
        }
        String name = magnet == null ? fileName(file) : magnet.startsWith("magnet:") ? magnetName(magnet)
                : String.valueOf(Uri.parse(magnet).getLastPathSegment());
        boolean plain = magnet != null && !magnet.startsWith("magnet:") && !magnet.toLowerCase().contains(".torrent");
        final String m = magnet;
        final Uri f = file;
        new AlertDialog.Builder(this)
                .setTitle("Last ned på NAS-en?")
                .setMessage(name + "\n\n" + (plain ? "NAS-en henter fila selv til Felles/Nedlastninger" : "Torrenten legges "
                        + "til i nedlastingene på NAS-en") + ". Den lastes ned der – telefonen trenger ikke være på.")
                .setPositiveButton("Last ned", (dlg, w) -> send(m, f, false))
                .setNeutralButton(plain ? null : "Legg til på pause", plain ? null : (dlg, w) -> send(m, f, true))
                .setNegativeButton("Avbryt", (dlg, w) -> finish())
                .setOnCancelListener((dlg) -> finish())
                .show();
    }

    private void send(String magnet, Uri file, boolean paused) {
        Toast.makeText(this, "Sender til NAS-en …", Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            String msg;
            try {
                JSONObject t = Net.target(this);
                String base = t.getString("base");
                String tok = Net.token(this, t.optString("name"));
                if (magnet != null && !magnet.startsWith("magnet:") && !magnet.toLowerCase().contains(".torrent")) {
                    JSONObject body = new JSONObject().put("a", "nas").put("do", "funk").put("op", "hent").put("url", magnet);
                    JSONObject r = new JSONObject(Net.request(base + "/api/action", tok, body.toString(), 8000));
                    msg = r.optBoolean("ok") ? "⬇ " + r.optString("msg") : "Feil: " + r.optString("msg");
                } else if (magnet != null) {
                    JSONObject body = new JSONObject().put("a", "nas").put("do", "torrent").put("op", "add")
                            .put("uri", magnet).put("paused", paused);
                    JSONObject r = new JSONObject(Net.request(base + "/api/action", tok, body.toString(), 8000));
                    msg = r.optBoolean("ok") ? "⬇ " + r.optString("msg") : "Feil: " + r.optString("msg");
                } else {
                    byte[] data = read(file);
                    JSONObject r = new JSONObject(Net.postBytes(base + "/api/nas/torrentfile?paused=" + (paused ? 1 : 0),
                            tok, data, "application/x-bittorrent", 8000));
                    msg = r.optBoolean("ok") ? "⬇ " + r.optString("msg") : "Feil: " + r.optString("error");
                }
            } catch (Exception e) {
                msg = "Kunne ikke legge til torrenten: " + e.getMessage();
            }
            final String out = msg;
            runOnUiThread(() -> done(out));
        }).start();
    }

    private byte[] read(Uri u) throws Exception {
        try (InputStream in = getContentResolver().openInputStream(u)) {
            if (in == null) throw new Exception("fikk ikke lest fila");
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) > 0) {
                out.write(buf, 0, n);
                if (out.size() > MAX) throw new Exception("fila er for stor til å være en .torrent-fil");
            }
            return out.toByteArray();
        }
    }

    private String fileName(Uri u) {
        try (Cursor c = getContentResolver().query(u, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (c != null && c.moveToFirst()) return c.getString(0);
        } catch (Exception ignored) {
            // bruk siste del av adressen
        }
        String s = u.getLastPathSegment();
        return s == null ? "torrent" : s;
    }

    private static String magnetName(String m) {
        try {
            for (String part : m.substring(m.indexOf('?') + 1).split("&")) {
                if (part.startsWith("dn=")) return URLDecoder.decode(part.substring(3), "UTF-8");
            }
        } catch (Exception ignored) {
            // ingen navn i lenken
        }
        return "Magnetlenke";
    }

    private void done(String msg) {
        Toast.makeText(this, msg, Toast.LENGTH_LONG).show();
        finish();
    }
}
