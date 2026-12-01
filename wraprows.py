"""Knapperader som tilpasser seg vindusbredden: knappene krymper først, og når de ikke får plass, legger de seg
på en ny linje under de andre (som tekst). Brukes på alle vanlige rader med bare knapper i hele programmet.

Raden beholdes (samme Gtk.Box) – bare plasseringen byttes (egen LayoutManager), så koden som legger til eller
fjerner knapper i raden senere virker som før. Knapper som hører sammen («linked»), og toppfeltet, røres ikke.
"""
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

_BUTTONS = (Gtk.Button, Gtk.MenuButton, Gtk.DropDown)


def _kids(w):
    c = w.get_first_child()
    while c is not None:
        if c.should_layout():
            yield c
        c = c.get_next_sibling()


class WrapLayout(Gtk.LayoutManager):
    def __init__(self, spacing=6, homogeneous=False):
        super().__init__()
        self.spacing = spacing
        self.line_spacing = max(4, spacing)
        self.homogeneous = homogeneous

    def do_get_request_mode(self, _widget):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def _sizes(self, widget):
        out = []
        for c in _kids(widget):
            mn, nat, _a, _b = c.measure(Gtk.Orientation.HORIZONTAL, -1)
            out.append((c, mn, max(mn, nat)))
        return out

    def _lines(self, sizes, width):
        """Del barna i linjer: så mange som får plass med minstebredden sin."""
        lines, cur, used = [], [], 0
        for item in sizes:
            need = item[1] + (self.spacing if cur else 0)
            if cur and used + need > width:
                lines.append(cur)
                cur, used = [], 0
                need = item[1]
            cur.append(item)
            used += need
        if cur:
            lines.append(cur)
        return lines

    def _widths(self, line, width):
        avail = max(0, width - self.spacing * (len(line) - 1))
        if self.homogeneous:
            return [max(mn, avail // len(line)) for _c, mn, _n in line]
        nat = sum(n for _c, _m, n in line)
        mn = sum(m for _c, m, _n in line)
        if nat <= avail:                                     # plass nok: naturlig bredde, ekstra til de som vil vokse
            ws = [n for _c, _m, n in line]
            grow = [i for i, (c, _m, _n) in enumerate(line) if c.get_hexpand()]
            if grow:
                extra = (avail - nat) // len(grow)
                for i in grow:
                    ws[i] += extra
            return ws
        f = (avail - mn) / (nat - mn) if nat > mn else 0     # krymp alle mot minstebredden
        return [int(m + (n - m) * max(0.0, f)) for _c, m, n in line]

    def _line_h(self, line, ws):
        return max((c.measure(Gtk.Orientation.VERTICAL, w)[1] for (c, _m, _n), w in zip(line, ws)), default=0)

    def do_measure(self, widget, orientation, for_size):
        sizes = self._sizes(widget)
        if not sizes:
            return 0, 0, -1, -1
        if orientation == Gtk.Orientation.HORIZONTAL:
            mn = max(m for _c, m, _n in sizes)
            nat = sum(n for _c, _m, n in sizes) + self.spacing * (len(sizes) - 1)
            return mn, nat, -1, -1
        width = for_size if for_size > 0 else sum(n for _c, _m, n in sizes) + self.spacing * (len(sizes) - 1)
        lines = self._lines(sizes, width)
        h = sum(self._line_h(ln, self._widths(ln, width)) for ln in lines) + self.line_spacing * (len(lines) - 1)
        return h, h, -1, -1

    def do_allocate(self, widget, width, height, _baseline):
        sizes = self._sizes(widget)
        y = 0
        rtl = widget.get_direction() == Gtk.TextDirection.RTL
        for line in self._lines(sizes, width):
            ws = self._widths(line, width)
            lh = self._line_h(line, ws)
            x = 0
            for (c, _m, _n), w in zip(line, ws):
                a = Gdk.Rectangle()
                a.x, a.y, a.width, a.height = (width - x - w if rtl else x), y, w, lh
                c.size_allocate(a, -1)
                x += w + self.spacing
            y += lh + self.line_spacing


def _qualifies(box):
    if type(box) is not Gtk.Box or box.get_orientation() != Gtk.Orientation.HORIZONTAL:
        return False
    if box.has_css_class("linked") or box.has_css_class("ks-nowrap"):
        return False
    kids = list(_kids(box))
    if len(kids) < 2 or not all(isinstance(k, _BUTTONS) for k in kids):
        return False
    p = box.get_parent()
    while p is not None:                                     # toppfeltet og menyer holdes som de er
        if isinstance(p, (Gtk.HeaderBar, Gtk.Popover)) or p.has_css_class("linked"):
            return False
        p = p.get_parent()
    return True


def apply(root):
    """Gå gjennom en side og gjør alle rene knapperader om til rader som bryter linjen. Trygt å kalle ofte."""
    if root is None:
        return 0
    n = 0
    stack = [root]
    while stack:
        w = stack.pop()
        if isinstance(w, Gtk.Box) and not isinstance(w.get_layout_manager(), WrapLayout) and _qualifies(w):
            w.set_layout_manager(WrapLayout(w.get_spacing() or 6, w.get_homogeneous()))
            n += 1
        c = w.get_last_child()
        while c is not None:
            stack.append(c)
            c = c.get_prev_sibling()
    return n


def install(window, visible_page):
    """Hold synlig side oppdatert: ved sidebytte, når vinduet endrer størrelse, og jevnlig for nye knapperader."""
    st = {"t": 0}

    def run():
        st["t"] = 0
        try:
            apply(visible_page())
        except Exception:  # noqa: BLE001 – utseende, aldri viktig nok til å stoppe noe
            pass
        return False

    def soon(*_):
        if not st["t"]:
            st["t"] = GLib.timeout_add(250, run)
    window.connect("notify::default-width", soon)
    GLib.timeout_add_seconds(3, lambda: (window.get_mapped() and run(), True)[1])
    return soon
