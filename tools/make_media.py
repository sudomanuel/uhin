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

if __name__ == '__main__':
    startup_gif(); tank_response(); print('ok')
