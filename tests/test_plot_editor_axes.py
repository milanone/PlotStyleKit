"""plot_editor.pyw on a figure with several plots: the controls act on the plot chosen in 'Grafico:' or clicked.

Hidden Tk window, matplotlib MouseEvents on the editor canvas. Needs a screen (skipped without one).
"""
import importlib.util
import os
import pickle
import tkinter as tk
from unittest import mock

import matplotlib
matplotlib.use('TkAgg')
import numpy as np
import pytest
from matplotlib.backend_bases import MouseEvent
from matplotlib.figure import Figure

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'plot_editor.pyw')
_spec = importlib.util.spec_from_file_location('plot_editor_axes', _PATH)
pe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pe)


@pytest.fixture(scope='module')
def tk_root():
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("Tk not available: %s" % e)
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def editor(tk_root):
    top = tk.Toplevel(tk_root)
    ed = pe.PlotEditor(top)
    fig = Figure(figsize=(6.3, 3.5))
    left, right = fig.subplots(1, 2)
    left.plot([1, 10, 100], [1.0, 0.5, 0.0], label="decay")
    right.plot([10, 100, 1000], [0.0, 1.0, 0.0], label="sizes")
    for ax, title in ((left, "Correlogram"), (right, "Distribution")):
        ax.set_xscale('log')
        ax.set_title(title)
        ax.legend()
    ed.carica_figura(fig, title="two plots")
    top.update()
    yield ed
    top.destroy()


def click(ed, ax):
    ed.canvas.draw()
    x, y = ax.transAxes.transform((0.2, 0.2))
    event = MouseEvent('button_press_event', ed.canvas, x, y, 1)
    event._process()
    MouseEvent('button_release_event', ed.canvas, x, y, 1)._process()


def test_selector_lists_the_plots_and_the_controls_follow(editor):
    left, right = editor.fig.axes
    assert editor.f_axes_bar.winfo_manager() == 'pack'
    assert list(editor.cb_axes['values']) == ["1: Correlogram", "2: Distribution"]
    assert editor.ax is left
    editor.cb_axes.current(1)
    editor.cb_axes.event_generate('<<ComboboxSelected>>')
    editor.root.update()
    assert editor.ax is right and editor.var_title.get() == "Distribution"
    editor.var_xmin.set("20")
    editor.var_xmax.set("500")
    editor._apply_limits()
    assert right.get_xlim() == (20.0, 500.0) and left.get_xlim()[0] < 5      # only the chosen plot
    editor.var_ylabel.set("Weight")
    editor._apply_ylabel()
    assert right.get_ylabel() == "Weight" and left.get_ylabel() == ""


def test_a_click_selects_the_plot(editor):
    left, right = editor.fig.axes
    click(editor, right)
    assert editor.ax is right and editor.cb_axes.current() == 1
    click(editor, left)
    assert editor.ax is left and editor.var_title.get() == "Correlogram"


def test_both_plots_keep_their_size_and_log_ticks_survive(editor):
    editor._relayout()
    left, right = editor.fig.axes
    np.testing.assert_allclose(left.get_position().bounds[1::2], right.get_position().bounds[1::2], atol=0.02)
    locator = type(left.xaxis.get_major_locator())
    editor._apply_tick_step()                                   # the entries are empty on a log axis
    assert type(left.xaxis.get_major_locator()) is locator
    assert editor.var_tick_step_x.get() == ""


def test_save_with_both_legends_draggable(editor, tmp_path):
    click(editor, editor.fig.axes[1])
    editor._path = str(tmp_path / "two.fig.pickle")
    with mock.patch.object(pe.messagebox, 'showinfo'), mock.patch.object(pe.messagebox, 'showerror') as error:
        editor.salva_pickle()
    error.assert_not_called()
    with open(editor._path, 'rb') as f:
        again = pickle.load(f)
    assert [a.get_title() for a in again.axes] == ["Correlogram", "Distribution"]
    assert all(leg.get_draggable() for leg in editor._legends())          # back on after saving


def test_a_single_plot_has_no_selector(tk_root):
    top = tk.Toplevel(tk_root)
    ed = pe.PlotEditor(top)
    fig = Figure()
    fig.add_subplot(111).plot([0, 1], [0, 1])
    ed.carica_figura(fig, title="one")
    top.update()
    assert ed.f_axes_bar.winfo_manager() == ''
    top.destroy()
