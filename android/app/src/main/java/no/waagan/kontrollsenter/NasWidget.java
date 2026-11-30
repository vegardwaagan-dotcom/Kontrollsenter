package no.waagan.kontrollsenter;

import android.content.Context;
import android.widget.RemoteViews;

import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/** «NAS-en»: ledig plass, torrent-fart og diskhelse (tallene kommer fra PC-ens bakgrunnssjekker). */
public class NasWidget extends KsWidget {
    int layout() { return R.layout.widget_nas; }

    static String size(double b) {
        String[] u = {"B", "kB", "MB", "GB", "TB"};
        int i = 0;
        while (b >= 1024 && i < 4) {
            b /= 1024;
            i++;
        }
        return (i >= 3 ? String.format(Locale.ROOT, "%.1f", b).replace('.', ',') : String.valueOf(Math.round(b))) + " " + u[i];
    }

    void fill(Context c, RemoteViews v, JSONObject d) {
        JSONObject n = d.optJSONObject("nas");
        if (n == null) {
            v.setTextViewText(R.id.w_free, "–");
            v.setTextViewText(R.id.w_dl, "–");
            v.setTextViewText(R.id.w_disk, "–");
            v.setTextViewText(R.id.w_sub, "Slå på NAS-styring i Kontrollsenter på PC-en");
            return;
        }
        v.setTextViewText(R.id.w_free, n.has("ledig") && !n.isNull("ledig") ? size(n.optDouble("ledig")) : "–");
        v.setTextViewText(R.id.w_dl, n.has("down") ? "↓ " + size(n.optDouble("down")) + "/s" : "–");
        v.setTextViewText(R.id.w_disk, n.has("temp") && !n.isNull("temp")
                ? (n.optBoolean("disk_ok", true) ? "✓ " : "⚠ ") + n.optInt("temp") + "°" : "–");
        long t = (long) (n.optDouble("t", n.optDouble("t_nas", 0)) * 1000);
        v.setTextViewText(R.id.w_sub, n.optInt("aktive", 0) + " torrenter aktive"
                + (t > 0 ? " · " + new SimpleDateFormat("HH:mm", Locale.ROOT).format(new Date(t)) : ""));
    }
}
