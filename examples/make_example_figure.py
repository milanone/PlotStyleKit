"""Write a synthetic matplotlib figure as a pickle, to try plot_editor.pyw without your own figure.

    py examples/make_example_figure.py            # -> example.fig.pickle in the current folder
    pythonw plot_editor.pyw example.fig.pickle

Three made-up absorption spectra (sums of Gaussian bands) with a legend and two free text labels, styled with
origin_style. Nothing here is a real measurement: the README screenshot is taken from this figure.
"""
import pickle
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import origin_style  # noqa: E402


def make_figure():
    origin_style.applica_rcparams()
    x = np.linspace(350, 800, 451)
    band = lambda c, w, h: h * np.exp(-0.5 * ((x - c) / w) ** 2)  # noqa: E731
    fig, ax = plt.subplots()
    ax.plot(x, band(430, 22, 0.92) + band(560, 30, 0.35) + 0.02, label="sample A")
    ax.plot(x, band(445, 25, 0.62) + band(580, 34, 0.55) + 0.02, label="sample B")
    ax.plot(x, band(420, 20, 0.30) + band(540, 28, 0.78) + band(700, 45, 0.18) + 0.02, label="sample C")
    ax.set_xlabel("Wavelength (nm)")
    ax.set_ylabel("Absorbance")
    ax.set_xlim(350, 800)
    ax.set_ylim(0, 1.05)
    ax.text(432, 0.96, "430", ha="center")
    ax.text(558, 0.83, "540", ha="center")
    ax.legend(loc="upper right")
    origin_style.applica_stile_origin(ax, fig, set_size=True, preset="single")
    return fig


if __name__ == "__main__":
    out = Path("example.fig.pickle")
    with open(out, "wb") as f:
        pickle.dump(make_figure(), f)
    print("wrote", out.resolve())
