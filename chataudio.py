"""Kontrollsenters egen lydmotor for samtaler – uten GStreamer.

Bruker bare det som finnes på alle moderne Linux-PC-er: PipeWire (pw-record / pw-play) til mikrofon og avspilling, og
libopus (via ctypes) til å pakke lyden. Sender og tar imot nøyaktig samme format som GStreamer-veien (RTP, Opus,
payload 96, 48 kHz mono, 20 ms), så en PC med denne motoren snakker fint med en PC som bruker GStreamer.

Objektene ligner GStreamer-rørene i chatvc (get_by_name("out").emit("add", ip, port), get_by_name("mv"), set_state),
så resten av talekanalen kan bruke dem uten å vite forskjell.
"""
import array
import collections
import ctypes
import ctypes.util
import json
import math
import os
import random
import shutil
import socket
import struct
import subprocess
import threading
import time

RATE, FRAME = 48000, 960              # 20 ms
APP = 2048                            # OPUS_APPLICATION_VOIP
_LIB = {}


def _opus():
    if "lib" not in _LIB:
        lib = None
        name = ctypes.util.find_library("opus")
        for cand in ([name] if name else []) + ["libopus.so.0", "libopus.so"]:
            try:
                lib = ctypes.CDLL(cand)
                break
            except OSError:
                continue
        if lib is not None:
            lib.opus_encoder_create.restype = ctypes.c_void_p
            lib.opus_encoder_create.argtypes = [ctypes.c_int32, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
            lib.opus_decoder_create.restype = ctypes.c_void_p
            lib.opus_decoder_create.argtypes = [ctypes.c_int32, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
            lib.opus_encode.restype = ctypes.c_int32
            lib.opus_encode.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_int32]
            lib.opus_decode.restype = ctypes.c_int
            lib.opus_decode.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p, ctypes.c_int,
                                        ctypes.c_int]
            lib.opus_encoder_destroy.argtypes = [ctypes.c_void_p]
            lib.opus_decoder_destroy.argtypes = [ctypes.c_void_p]
        _LIB["lib"] = lib
    return _LIB["lib"]


def available():
    """Kan samtaler kjøre med denne motoren (Linux med PipeWire og libopus)?"""
    return bool(shutil.which("pw-record") and shutil.which("pw-play") and _opus() is not None)


def _rms_db(pcm):
    if not pcm:
        return -100.0
    s = sum(x * x for x in pcm[::4]) / max(1, len(pcm[::4]))
    return 20 * math.log10(math.sqrt(s) / 32768) if s > 0 else -100.0


class _Enc:
    def __init__(self, bitrate=32000):
        L, err = _opus(), ctypes.c_int()
        self.L, self.h = L, L.opus_encoder_create(RATE, 1, APP, ctypes.byref(err))
        if not self.h:
            raise OSError("opus-koderen startet ikke")
        L.opus_encoder_ctl(ctypes.c_void_p(self.h), ctypes.c_int(4002), ctypes.c_int32(bitrate))   # SET_BITRATE
        self.out = ctypes.create_string_buffer(1500)

    def encode(self, pcm_bytes):
        n = self.L.opus_encode(self.h, pcm_bytes, FRAME, self.out, 1500)
        return self.out.raw[:n] if n > 0 else b""

    def close(self):
        if self.h:
            self.L.opus_encoder_destroy(self.h)
            self.h = None


class _Dec:
    def __init__(self):
        L, err = _opus(), ctypes.c_int()
        self.L, self.h = L, L.opus_decoder_create(RATE, 1, ctypes.byref(err))
        self.pcm = (ctypes.c_int16 * (FRAME * 6))()

    def decode(self, data):
        n = self.L.opus_decode(self.h, data, len(data), self.pcm, FRAME * 6, 0) if data else \
            self.L.opus_decode(self.h, None, 0, self.pcm, FRAME, 0)            # tapt pakke: Opus fyller inn (PLC)
        return array.array("h", bytes(self.pcm)[: max(0, n) * 2]) if n > 0 else array.array("h", [0] * FRAME)

    def close(self):
        if self.h:
            self.L.opus_decoder_destroy(self.h)
            self.h = None


class _Prop:
    """Lite «GStreamer-element» med set_property/emit, som chatvc forventer."""
    def __init__(self, owner, kind):
        self.o, self.kind = owner, kind

    def set_property(self, k, v):
        self.o.props[k] = v

    def emit(self, sig, ip, port):
        with self.o.lock:
            if sig == "add":
                self.o.targets.add((ip, int(port)))
            elif sig == "remove":
                self.o.targets.discard((ip, int(port)))


class Sender:
    """Mikrofon -> Opus -> RTP til alle deltakerne."""

    def __init__(self, mic, ssrc, on_level):
        self.mic, self.ssrc, self.on_level = mic, ssrc, on_level
        self.targets, self.props, self.lock = set(), {"volume": 1.0, "mute": False}, threading.Lock()
        self.proc = self.sock = None
        self.run = False

    def get_by_name(self, name):
        return _Prop(self, name)

    def set_state(self, state):
        if str(getattr(state, "value_nick", state)).lower() in ("playing", "4"):
            self.start()
        else:
            self.stop()

    def start(self):
        if self.run:
            return
        self.run = True
        cmd = ["pw-record", "--raw", "--rate", str(RATE), "--channels", "1", "--format", "s16", "--latency", "20ms",
               "-P", json.dumps({"application.name": "Kontrollsenter samtale", "media.role": "phone"})]
        if self.mic:
            cmd += ["--target", self.mic]
        if os.environ.get("KS_VC_TEST") == "1":          # tester: tone i stedet for mikrofonen
            import sys
            tone = ("import sys,math,struct,time\n"
                    "i=0\nwhile True:\n"
                    " sys.stdout.buffer.write(b''.join(struct.pack('<h',int(6000*math.sin(2*math.pi*440*(i+k)/48000))) "
                    "for k in range(960)));sys.stdout.flush();i+=960;time.sleep(0.02)")
            cmd = [sys.executable, "-c", tone]
        self.proc = subprocess.Popen(cmd if os.environ.get("KS_VC_TEST") == "1" else cmd + ["-"],
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        threading.Thread(target=self._loop, daemon=True, name="tale-sender").start()

    def _loop(self):
        enc = _Enc()
        seq, ts = random.randint(0, 65535), random.randint(0, 2 ** 31)
        need = FRAME * 2
        try:
            while self.run and self.proc and self.proc.poll() is None:
                buf = self.proc.stdout.read(need)
                if not buf or len(buf) < need:
                    break
                pcm = array.array("h", buf)
                vol = float(self.props.get("volume", 1.0))
                if vol != 1.0:
                    pcm = array.array("h", (max(-32768, min(32767, int(x * vol))) for x in pcm))
                self.on_level("me", _rms_db(pcm))
                seq, ts = (seq + 1) & 0xFFFF, (ts + FRAME) & 0xFFFFFFFF
                if self.props.get("mute"):
                    continue
                pkt = struct.pack("!BBHII", 0x80, 96, seq, ts, self.ssrc) + enc.encode(pcm.tobytes())
                with self.lock:
                    targets = list(self.targets)
                for t in targets:
                    try:
                        self.sock.sendto(pkt, t)
                    except OSError:
                        pass
        finally:
            enc.close()

    def stop(self):
        self.run = False
        if self.proc:
            self.proc.terminate()
            self.proc = None
        if self.sock:
            self.sock.close()
            self.sock = None


class Receiver:
    """RTP/Opus fra deltakerne -> blandes -> én avspilling (pw-play) i lydutgangen du har valgt."""

    def __init__(self, port, speaker, on_level):
        self.port, self.speaker, self.on_level = port, speaker, on_level
        self.props, self.lock = {"volume": 1.0}, threading.Lock()
        self.q = {}                          # ssrc -> deque av pakker
        self.dec = {}                        # ssrc -> _Dec
        self.seen = {}                       # ssrc -> sist hørt
        self.run = False
        self.sock = self.proc = None

    def get_by_name(self, name):
        return _Prop(self, name)

    def set_state(self, state):
        if str(getattr(state, "value_nick", state)).lower() in ("playing", "4"):
            self.start()
        else:
            self.stop()

    def start(self):
        if self.run:
            return
        self.run = True
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("0.0.0.0", self.port))
        self.sock.settimeout(0.5)
        cmd = ["pw-play", "--raw", "--rate", str(RATE), "--channels", "1", "--format", "s16", "--latency", "60ms",
               "--volume", "1.0", "-P", json.dumps({"application.name": "Kontrollsenter samtale", "media.role": "phone"})]
        if self.speaker:
            cmd += ["--target", self.speaker]
        self.proc = subprocess.Popen(cmd + ["-"], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._recv, daemon=True, name="tale-mottak").start()
        threading.Thread(target=self._mix, daemon=True, name="tale-mikser").start()

    def _recv(self):
        while self.run:
            try:
                data, _a = self.sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            if len(data) < 12 or (data[0] >> 6) != 2 or (data[1] & 0x7F) != 96:
                continue
            cc = data[0] & 0x0F
            ssrc = struct.unpack("!I", data[8:12])[0]
            payload = data[12 + 4 * cc:]
            with self.lock:
                q = self.q.setdefault(ssrc, collections.deque(maxlen=12))
                q.append(payload)
                self.seen[ssrc] = time.time()

    def _mix(self):
        nxt = time.monotonic()
        started = {}
        while self.run and self.proc and self.proc.poll() is None:
            nxt += FRAME / RATE
            mix = [0] * FRAME
            any_audio = False
            now = time.time()
            with self.lock:
                ssrcs = list(self.q)
            for ssrc in ssrcs:
                if now - self.seen.get(ssrc, 0) > 5:           # borte: rydd opp
                    with self.lock:
                        self.q.pop(ssrc, None)
                    d = self.dec.pop(ssrc, None)
                    if d:
                        d.close()
                    started.pop(ssrc, None)
                    continue
                q = self.q.get(ssrc)
                if not started.get(ssrc):                     # liten buffer først (jitter)
                    if q is None or len(q) < 3:
                        continue
                    started[ssrc] = True
                d = self.dec.get(ssrc) or self.dec.setdefault(ssrc, _Dec())
                with self.lock:
                    pkt = q.popleft() if q else None
                pcm = d.decode(pkt)                           # None -> tap fylles inn av Opus
                self.on_level(ssrc, _rms_db(pcm) if pkt else -100.0)
                for i in range(min(FRAME, len(pcm))):
                    mix[i] += pcm[i]
                any_audio = True
            vol = float(self.props.get("volume", 1.0))
            out = array.array("h", (max(-32768, min(32767, int(x * vol))) for x in mix)) if any_audio and vol > 0 \
                else array.array("h", bytes(FRAME * 2))
            try:
                self.proc.stdin.write(out.tobytes())
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                break
            delay = nxt - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            elif delay < -0.2:
                nxt = time.monotonic()

    def stop(self):
        self.run = False
        if self.sock:
            self.sock.close()
            self.sock = None
        if self.proc:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            self.proc.terminate()
            self.proc = None
        for d in self.dec.values():
            d.close()
        self.dec.clear()
