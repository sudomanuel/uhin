# renders the figures and the start-up animation used in the readme, all with the built-in engine
import os, subprocess, sys
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation, PillowWriter

HERE = os.path.dirname(os.path.abspath(__file__)); SRC = os.path.join(HERE, '..', 'src')
EX = os.path.join(HERE, '..', 'examples'); MED = os.path.join(HERE, '..', 'docs', 'media')
sys.path.insert(0, SRC)
import analisis, ecuacion

plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'axes.spines.top': False, 'axes.spines.right': False})
BLUE, RED, GREY = '#1f5fa8', '#c0392b', '#7f8c8d'

def startup_gif():
    csv = os.path.join(MED, '_colpitts.csv')
    subprocess.run([sys.executable, os.path.join(SRC, 'analisis.py'), os.path.join(EX, '02_colpitts.uhin'), 'tran', '60u', '2n',
                    '--empujon', 'C1', '--ver', 'C', '--csv', csv], check=True, capture_output=True)
    d = np.genfromtxt(csv, delimiter=',', names=True); os.remove(csv)
    t, v = d['t'] * 1e6, d['VC']
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(9, 4.8), gridspec_kw={'height_ratios': [1.25, 1]})
    fig.subplots_adjust(hspace=0.55, left=0.08, right=0.98, top=0.9, bottom=0.11)
    fig.suptitle('Colpitts oscillator, 2N2222A: start-up simulated by the built-in engine', fontsize=11, weight='bold')
    l1, = a1.plot([], [], color=BLUE, lw=0.6); a1.set_xlim(0, t[-1]); a1.set_ylim(v.min() - 0.3, v.max() + 0.3)
    a1.set_xlabel('time (µs)'); a1.set_ylabel('V(collector) (V)')
    l2, = a2.plot([], [], color=RED, lw=1.4); a2.set_ylim(v.min() - 0.3, v.max() + 0.3)
    a2.set_xlabel('time (µs), last 2 µs'); a2.set_ylabel('V (V)')
    txt = a2.text(1.0, 1.04, '', transform=a2.transAxes, ha='right', va='bottom', fontsize=9, color=GREY)
    n = 70; idx = np.linspace(len(t) * 0.05, len(t) - 1, n).astype(int)
    def frame(k):
        i = idx[k]; l1.set_data(t[:i], v[:i])
        w = t[i] - 2.0; m = t >= w
        m &= np.arange(len(t)) <= i
        l2.set_data(t[m], v[m]); a2.set_xlim(max(0, w), max(2, t[i]))
        seg = v[m]; txt.set_text(f't = {t[i]:5.1f} µs    Vpp = {seg.max() - seg.min():4.2f} V')
        return l1, l2, txt
    FuncAnimation(fig, frame, frames=n, blit=False).save(os.path.join(MED, 'oscillator_startup.gif'), writer=PillowWriter(fps=12), dpi=110)
    plt.close(fig)

def tank_response():
    prog, ses = analisis.sesion_de_uhin(os.path.join(EX, '05_tanque_rlc.uhin'))
    h = ecuacion.transferencia(ses.texto, 'T', 'ENT')
    f = np.logspace(5, 6.3, 800); H = np.array([h(2j * np.pi * x) for x in f])
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(7.5, 4.6), sharex=True)
    fig.subplots_adjust(hspace=0.12, left=0.11, right=0.98, top=0.9, bottom=0.12)
    fig.suptitle('Parallel RLC tank: H(s) = V(T)/V(ENT) derived from the text', fontsize=11, weight='bold')
    a1.semilogx(f, 20 * np.log10(np.abs(H)), color=BLUE); a1.set_ylabel('|H| (dB)'); a1.grid(alpha=0.3, which='both')
    a2.semilogx(f, np.degrees(np.angle(H)), color=RED); a2.set_ylabel('phase (°)'); a2.set_xlabel('frequency (Hz)'); a2.grid(alpha=0.3, which='both')
    a1.axvline(459.4e3, color=GREY, ls='--', lw=0.8); a1.text(470e3, -5, 'f0 = 459.4 kHz, Q = 28.6', fontsize=9, color=GREY)
    fig.savefig(os.path.join(MED, 'tank_response.png'), dpi=150); plt.close(fig)

def window_image(w):
    """a tk window rendered by windows (lists, labels and images), even when covered"""
    import ctypes
    from ctypes import wintypes
    from PIL import Image
    u, g = ctypes.windll.user32, ctypes.windll.gdi32
    w.update(); h = int(w.wm_frame(), 16)
    r = wintypes.RECT(); u.GetWindowRect(h, ctypes.byref(r)); W, H = r.right - r.left, r.bottom - r.top
    hdc = u.GetWindowDC(h); mdc = g.CreateCompatibleDC(hdc); bmp = g.CreateCompatibleBitmap(hdc, W, H); g.SelectObject(mdc, bmp)
    u.PrintWindow(h, mdc, 2)
    class BMI(ctypes.Structure):
        _fields_ = [('a', wintypes.DWORD), ('w', ctypes.c_long), ('h', ctypes.c_long), ('p', wintypes.WORD), ('b', wintypes.WORD),
                    ('c', wintypes.DWORD), ('s', wintypes.DWORD), ('x', ctypes.c_long), ('y', ctypes.c_long), ('u', wintypes.DWORD), ('i', wintypes.DWORD)]
    bi = BMI(ctypes.sizeof(BMI), W, -H, 1, 32, 0, 0, 0, 0, 0, 0); buf = ctypes.create_string_buffer(W * H * 4)
    g.GetDIBits(mdc, bmp, 0, H, buf, ctypes.byref(bi), 0)
    im = Image.frombuffer('RGBA', (W, H), buf, 'raw', 'BGRA', 0, 1).convert('RGB')
    g.DeleteObject(bmp); g.DeleteDC(mdc); u.ReleaseDC(h, hdc)
    cx, cy = w.winfo_rootx() - r.left, w.winfo_rooty() - r.top
    return im.crop((cx, cy, cx + w.winfo_width(), cy + w.winfo_height()))

def gallery():
    """contact sheet of every example, and an animation of the review in uhin studio"""
    import time, galeria, uhin_studio
    from PIL import Image
    if galeria.main(['--png', os.path.join(MED, 'examples_gallery.png')]) != 0: raise SystemExit('an example failed')
    app = uhin_studio.Studio([]); app.state('normal'); app.geometry('1200x800+0+0'); app.update()
    g = app.galeria(); g.geometry('1320x900+0+0'); g.update(); time.sleep(4)
    for _ in range(30): app.update(); time.sleep(0.2)             # thumbnails
    g.revisar_todo(); frames = [window_image(g)]
    while str(g.boton.cget('state')) == 'disabled':
        for _ in range(8): app.update(); time.sleep(0.1)
        frames.append(window_image(g))
    for _ in range(6): frames.append(window_image(g))
    small = [im.resize((1000, int(im.height * 1000 / im.width)), Image.LANCZOS).quantize(colors=128) for im in frames[::2]]
    small[0].save(os.path.join(MED, 'gallery_review.gif'), save_all=True, append_images=small[1:], duration=350, loop=0,
                  optimize=True)
    app.destroy(); print('examples_gallery.png, gallery_review.gif', len(small))

if __name__ == '__main__':
    if '--gallery' in sys.argv: gallery(); sys.exit(0)
    startup_gif(); tank_response(); gallery(); print('ok')
