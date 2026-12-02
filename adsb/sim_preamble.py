"""
ADS-B (Mode S, 1090 MHz) signal simulation.

1. Builds a real ADS-B message (DF17, identification of KLM1023).
2. Generates the ideal pulse waveform (preamble + PPM data).
3. Adds noise and samples at 2 MS/s, the way an RTL-SDR would see it.
4. Searches for the preamble in a long noisy buffer, decodes the bits and checks CRC-24.
5. Draws everything into adsb_simulation.png.

Run:  python3 sim_preamble.py [snr_db]
"""
import sys
import numpy as np
import matplotlib.pyplot as plt

# ---------------------------------------------------------------- parameters
MSG_HEX = "8D4840D6202CC371C32CE0576098"   # real DF17 message (callsign KLM1023)
FS = 2e6                                   # receiver sample rate (RTL-SDR)
SNR_DB = float(sys.argv[1]) if len(sys.argv) > 1 else 12.0
RNG = np.random.default_rng(7)

PREAMBLE_US = [0.0, 1.0, 3.5, 4.5]          # pulse start times, each 0.5 us wide
PULSE_US = 0.5
DATA_START_US = 8.0

# colors (validated reference palette, light mode)
C_SIGNAL = "#257de0"   # blue
C_PRE = "#f47230"      # orange
C_TEXT = "#191919"
C_MUTED = "#666666"
C_GRID = "#e6e6e6"


def hex_to_bits(h):
    return np.array([int(b) for b in bin(int(h, 16))[2:].zfill(len(h) * 4)], dtype=np.uint8)


def crc24_ok(bits):
    """Mode S CRC: remainder of the whole 112-bit message must be 0."""
    gen = np.array([int(b) for b in bin(0x1FFF409)[2:]], dtype=np.uint8)  # 25 bits
    m = bits.copy()
    for i in range(len(m) - 24):
        if m[i]:
            m[i:i + 25] ^= gen
    return not m[-24:].any()


def pulse_times(bits):
    """Start times (us) of every 0.5 us pulse: preamble + PPM data."""
    t = list(PREAMBLE_US)
    for i, b in enumerate(bits):
        t.append(DATA_START_US + i + (0.0 if b else 0.5))
    return t


def ideal_waveform(bits, fs, total_us):
    n = int(total_us * 1e-6 * fs)
    x = np.zeros(n)
    for t0 in pulse_times(bits):
        a, b = int(round(t0 * 1e-6 * fs)), int(round((t0 + PULSE_US) * 1e-6 * fs))
        x[a:b] = 1.0
    return x


def add_noise(clean, snr_db):
    """Complex baseband: carrier with random phase + complex Gaussian noise -> magnitude."""
    phase = RNG.uniform(0, 2 * np.pi)
    sig = clean * np.exp(1j * phase)
    sigma = 10 ** (-snr_db / 20) / np.sqrt(2)
    noise = sigma * (RNG.standard_normal(len(clean)) + 1j * RNG.standard_normal(len(clean)))
    return np.abs(sig + noise)


def preamble_score(mag):
    """Matched filter over the 16 preamble samples (8 us at 2 MS/s).
    Pulses on samples 0, 2, 7, 9 (+1); every other sample must be quiet (-1).
    Samples 10-15 matter: data always has a pulse every us, so 3 us of silence
    is what separates a real preamble from data that happens to look like one."""
    tmpl = -np.ones(16)
    tmpl[[0, 2, 7, 9]] = 1.0
    tmpl /= np.linalg.norm(tmpl)
    score = np.zeros(len(mag))
    for i in range(len(mag) - 16 - 224):
        w = mag[i:i + 16]
        score[i] = np.dot(w, tmpl) / (np.linalg.norm(w) + 1e-9)
    return score


def decode_at(mag, i):
    """Each bit = 2 samples: pulse in first half -> 1, second half -> 0."""
    s = mag[i + 16: i + 16 + 224]
    return (s[0::2] > s[1::2]).astype(np.uint8)


# ---------------------------------------------------------------- simulation
bits = hex_to_bits(MSG_HEX)
assert crc24_ok(bits), "reference message should pass CRC"

# (a) ideal waveform, fine time grid, first 20 us
FINE = 40e6
clean_fine = ideal_waveform(bits, FINE, 20)
t_fine = np.arange(len(clean_fine)) / FINE * 1e6

# (b) what the receiver samples: 2 MS/s with noise, first 20 us
clean_rx = ideal_waveform(bits, FS, 20)
rx = add_noise(clean_rx, SNR_DB)
t_rx = np.arange(len(rx)) / FS * 1e6

# (c) long buffer of noise with the message hidden at a random spot
BUF_US = 400
msg_offset = 137  # samples
long_clean = np.zeros(int(BUF_US * 1e-6 * FS))
msg_wave = ideal_waveform(bits, FS, 120)
long_clean[msg_offset:msg_offset + len(msg_wave)] = msg_wave
long_rx = add_noise(long_clean, SNR_DB)
score = preamble_score(long_rx)
found = int(np.argmax(score))
decoded = decode_at(long_rx, found)
bit_errors = int((decoded != bits).sum())
crc = crc24_ok(decoded)
decoded_hex = hex(int("".join(map(str, decoded)), 2))[2:].upper().zfill(28)

print(f"SNR            : {SNR_DB:.1f} dB")
print(f"message at     : sample {msg_offset}  (found at {found})")
print(f"sent           : {MSG_HEX}")
print(f"decoded        : {decoded_hex}")
print(f"bit errors     : {bit_errors}")
print(f"CRC            : {'OK' if crc else 'FAIL'}")

# ---------------------------------------------------------------- plot
plt.rcParams.update({
    "font.size": 10, "axes.edgecolor": C_MUTED, "axes.labelcolor": C_TEXT,
    "xtick.color": C_MUTED, "ytick.color": C_MUTED, "axes.spines.top": False,
    "axes.spines.right": False, "axes.grid": True, "grid.color": C_GRID, "grid.linewidth": 0.8,
})
fig, axes = plt.subplots(3, 1, figsize=(12, 10.5), gridspec_kw={"hspace": 0.55})


def shade_preamble(ax):
    ax.axvspan(0, DATA_START_US, color=C_PRE, alpha=0.08, lw=0)
    ax.text(4, 1.33, "Preamble (8 µs) — fixed pattern, no data", ha="center", color=C_TEXT, fontsize=9)


def bit_labels(ax, n_bits=12):
    for i in range(n_bits + 1):
        ax.axvline(DATA_START_US + i, color=C_MUTED, lw=0.6, ls=":")
    for i in range(n_bits):
        ax.text(DATA_START_US + i + 0.5, 1.18, str(bits[i]), ha="center", color=C_TEXT, fontsize=10, weight="bold")
    ax.text(14, 1.33, "Data — PPM: pulse in 1st half = 1, 2nd half = 0", ha="center", color=C_TEXT, fontsize=9)


# --- panel 1: ideal
ax = axes[0]
shade_preamble(ax)
bit_labels(ax)
ax.plot(t_fine, clean_fine, color=C_SIGNAL, lw=2)
for t0 in PREAMBLE_US:
    ax.annotate(f"{t0:g}", (t0 + 0.25, 1.0), (t0 + 0.25, 1.06), ha="center", color=C_PRE, fontsize=9, weight="bold")
ax.set_xlim(-0.5, 20)
ax.set_ylim(-0.1, 1.45)
ax.set_title("1. Ideal transmitted signal (amplitude envelope)", loc="left", color=C_TEXT, weight="bold")
ax.set_xlabel("time [µs]")
ax.set_ylabel("amplitude")

# --- panel 2: what the receiver sees
ax = axes[1]
shade_preamble(ax)
bit_labels(ax)
ax.plot(t_fine, clean_fine * rx.max() / 1.25, color=C_MUTED, lw=1, alpha=0.5, label="ideal (scaled)")
ax.plot(t_rx, rx / rx.max() * 1.1, color=C_SIGNAL, lw=1.2, marker="o", ms=5, label="received samples @ 2 MS/s")
for k in [0, 2, 7, 9]:
    ax.plot(t_rx[k], rx[k] / rx.max() * 1.1, "o", ms=10, mfc="none", mec=C_PRE, mew=2)
ax.set_xlim(-0.5, 20)
ax.set_ylim(-0.1, 1.45)
ax.set_title(f"2. What the RTL-SDR sees: 2 samples per µs + noise (SNR {SNR_DB:g} dB). "
             "Orange rings = samples 0, 2, 7, 9", loc="left", color=C_TEXT, weight="bold")
ax.set_xlabel("time [µs]")
ax.set_ylabel("|IQ| (normalized)")
ax.legend(loc="upper right", frameon=False, fontsize=9, ncol=2, bbox_to_anchor=(1, -0.18))

# --- panel 3: detection
ax = axes[2]
t_long = np.arange(len(long_rx)) / FS * 1e6
ax.plot(t_long, long_rx / long_rx.max(), color=C_SIGNAL, lw=0.8, label="received |IQ|")
ax.plot(t_long, np.clip(score, 0, None) / max(score.max(), 1e-9) * 0.9 - 1.1, color=C_PRE, lw=1.2, label="preamble score")
ax.axvline(found / FS * 1e6, color=C_TEXT, lw=1, ls="--")
ax.text(found / FS * 1e6 + 3, -0.25,
        f"detected at {found / FS * 1e6:.1f} µs\nbit errors: {bit_errors}/112   CRC: {'OK' if crc else 'FAIL'}",
        color=C_TEXT, fontsize=9, va="center")
ax.set_xlim(0, BUF_US)
ax.set_yticks([])
ax.set_title("3. Finding the message in 400 µs of noise: the score peaks where the preamble starts",
             loc="left", color=C_TEXT, weight="bold")
ax.set_xlabel("time [µs]")
ax.legend(loc="upper right", frameon=False, fontsize=9)

fig.savefig(__file__.replace("sim_preamble.py", "adsb_simulation.png"), dpi=150, bbox_inches="tight")
print("saved adsb_simulation.png")
