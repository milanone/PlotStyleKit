"""Plot Editor — riapre una figura matplotlib salvata come pickle da
KleistekManager (File → Save Figure) e permette di modificarne le proprietà
dal vivo, perché il pickle NON è un raster congelato ma l'oggetto Figure/Axes
originale con tutte le sue proprietà (font, scala, spessori, tick, colori,
legenda). Le modifiche si applicano subito sul grafico; si può poi ri-salvare
il pickle o esportare in PNG/SVG/PDF.

Uso:
    pythonw plot_editor.pyw [figura.fig.pickle]
oppure trascina un pickle nella finestra / File → Open pickle.
"""
import os
import sys
import pickle
import traceback
import numpy as np
import tkinter as tk
from tkinter import filedialog, messagebox, colorchooser, simpledialog, ttk
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.ticker import AutoLocator, MultipleLocator, NullFormatter
import matplotlib.colors as mcolors
import matplotlib.text as mtext
import matplotlib.font_manager as fm

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except ImportError:
    HAS_DND = False

# Stile "Origin-like" condiviso (stessa cartella), con fallback no-op se manca.
try:
    import importlib.util as _ilu
    _os_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'origin_style.py')
    _spec = _ilu.spec_from_file_location('origin_style', _os_path)
    origin_style = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(origin_style)
except Exception as _e:
    origin_style = None
    _origin_style_error = _e

DATA_OPS = ['Aggiungi costante (y + c)', 'Moltiplica (y × c)', 'Sposta x (x + c)',
            'Normalizza: massimo = c', 'Normalizza: y(x = c) = 1', 'Sottrai il minimo (y − min)']
LINESTYLES = ['-', '--', '-.', ':', 'None']
LEGEND_LOCS = ['best', 'upper right', 'upper left', 'lower left', 'lower right',
               'right', 'center left', 'center right', 'lower center',
               'upper center', 'center']


class PlotEditor:
    def __init__(self, root, path=None):
        self.root = root
        self.root.title("Plot Editor (matplotlib pickle)")
        try:   # window icon, as a courtesy: the editor works without it (Windows only, .ico)
            self.root.iconbitmap(os.path.join(os.path.dirname(os.path.abspath(__file__)), "plot_editor.ico"))
        except tk.TclError:
            pass
        self.root.geometry("1300x820")

        self.fig = None
        self.ax = None
        self.canvas = None
        self.toolbar = None
        self._txt_drag = None    # a free text label being dragged: dict(text, dx, dy, x0, y0, moved)
        self._path = None
        self.initialdir = None  # folder where the save dialogs open; a host app may set it (its data folder)
        self._syncing = False   # blocca gli handler durante il popolamento dei controlli
        self._font_family = None # famiglia font scelta (riapplicata ai tick a ogni draw)

        if HAS_DND:
            try:
                self.root.drop_target_register(DND_FILES)
                self.root.dnd_bind('<<Drop>>', self._on_drop)
            except (AttributeError, tk.TclError):
                pass

        # --- MENU ---
        menubar = tk.Menu(root)
        m = tk.Menu(menubar, tearoff=0)
        m.add_command(label="Open pickle...", command=self.apri_dialog)
        m.add_command(label="Save pickle", command=self.salva_pickle)
        m.add_command(label="Save pickle As...", command=self.salva_pickle_as)
        m.add_separator()
        m.add_command(label="Export image (PNG/SVG/PDF)...", command=self.esporta_immagine)
        m.add_separator()
        m.add_command(label="Exit", command=root.quit)
        menubar.add_cascade(label="File", menu=m)
        root.config(menu=menubar)

        # --- LAYOUT: sinistra grafico, destra controlli ---
        self.paned = tk.PanedWindow(root, orient=tk.HORIZONTAL, sashrelief=tk.RAISED, sashwidth=4)
        self.paned.pack(fill=tk.BOTH, expand=True)

        self.f_canvas = tk.Frame(self.paned, bg='#ffffff')
        self.paned.add(self.f_canvas, width=920)
        # Barra strumenti in alto, sotto un'area scrollabile che contiene il grafico:
        # se la finestra è più piccola della figura compaiono le scrollbar e il
        # grafico resta a dimensione fissa, invece di rimpicciolirsi/stirarsi.
        self.f_toolbar = tk.Frame(self.f_canvas, bg='#ffffff')
        self.f_toolbar.pack(side=tk.TOP, fill=tk.X)
        self.vbar = tk.Scrollbar(self.f_canvas, orient=tk.VERTICAL)
        self.vbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.hbar = tk.Scrollbar(self.f_canvas, orient=tk.HORIZONTAL)
        self.hbar.pack(side=tk.BOTTOM, fill=tk.X)
        self.scroll = tk.Canvas(self.f_canvas, bg='#ffffff', highlightthickness=0,
                                yscrollcommand=self.vbar.set, xscrollcommand=self.hbar.set)
        self.scroll.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.vbar.config(command=self.scroll.yview)
        self.hbar.config(command=self.scroll.xview)
        self._canvas_window = None
        self.scroll.bind('<Configure>', self._center_canvas)  # ricentra al resize del pannello

        self.f_ctrl = tk.Frame(self.paned, bg='#f0f4f7')
        self._build_controls()
        self.paned.add(self.f_ctrl, width=380)

        # dpi di visualizzazione a schermo (l'export è sempre a 300 dpi)
        self._display_dpi = 130
        self._screen_ppi = None   # PPI fisico reale del monitor, da calibrazione righello
        self._export_in = None    # dimensione di export (pollici), sorgente di verità

        if path:
            self.carica(path)

    # ==================================================================
    # COSTRUZIONE CONTROLLI
    # ==================================================================
    def _scrolled_tab(self, nb, title):
        """A notebook tab whose content scrolls (mouse wheel over it, or the bar): returns the inner frame."""
        bg = '#f0f4f7'
        outer = tk.Frame(nb, bg=bg)
        nb.add(outer, text=title)
        cv = tk.Canvas(outer, bg=bg, highlightthickness=0)
        vb = tk.Scrollbar(outer, orient=tk.VERTICAL, command=cv.yview)
        cv.configure(yscrollcommand=vb.set)
        vb.pack(side=tk.RIGHT, fill=tk.Y)
        cv.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        inner = tk.Frame(cv, bg=bg)
        win = cv.create_window((0, 0), window=inner, anchor='nw')
        inner.bind('<Configure>', lambda e: cv.configure(scrollregion=cv.bbox('all')))
        cv.bind('<Configure>', lambda e: cv.itemconfigure(win, width=e.width))

        def wheel(e):
            if inner.winfo_reqheight() > cv.winfo_height():      # nothing to scroll: leave the wheel alone
                cv.yview_scroll(-1 if e.delta > 0 else 1, 'units')
        cv.bind('<Enter>', lambda e: cv.bind_all('<MouseWheel>', wheel))
        cv.bind('<Leave>', lambda e: cv.unbind_all('<MouseWheel>'))
        return inner

    def _build_controls(self):
        bg = '#f0f4f7'
        # Buttons and hint stay visible under the tabs; the controls are grouped in scrollable tabs.
        self._ctrl_bottom = tk.Frame(self.f_ctrl, bg=bg)
        self._ctrl_bottom.pack(side=tk.BOTTOM, fill=tk.X)
        nb = ttk.Notebook(self.f_ctrl)
        nb.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self._nb = nb
        # figures with several plots: the controls act on the one chosen here (or clicked in the figure)
        self.f_axes_bar = tk.Frame(self.f_ctrl, bg=bg)
        tk.Label(self.f_axes_bar, text="Grafico:", bg=bg, font=('Arial', 9, 'bold')).pack(side=tk.LEFT, padx=(8, 4))
        self.var_axes = tk.StringVar()
        self.cb_axes = ttk.Combobox(self.f_axes_bar, textvariable=self.var_axes, width=34, state='readonly')
        self.cb_axes.pack(side=tk.LEFT, pady=4)
        self.cb_axes.bind('<<ComboboxSelected>>', lambda e: self._select_axes(self._data_axes()[self.cb_axes.current()]))
        t_fig = self._scrolled_tab(nb, "Figura")
        t_axes = self._scrolled_tab(nb, "Assi")
        t_leg = self._scrolled_tab(nb, "Legenda")
        t_lines = self._scrolled_tab(nb, "Linee")

        # --- Titolo & assi ---
        lf = tk.LabelFrame(t_fig, text="Titolo & assi", bg=bg, font=('Arial', 9, 'bold'))
        lf.pack(fill=tk.X, padx=8, pady=6)

        self.var_title = tk.StringVar()
        self.var_title_fs = tk.DoubleVar(value=12)
        self._row_text_fs(lf, 0, "Titolo:", self.var_title, self.var_title_fs, self._apply_title)

        self.var_xlabel = tk.StringVar()
        self.var_xlabel_fs = tk.DoubleVar(value=11)
        self._row_text_fs(lf, 1, "X label:", self.var_xlabel, self.var_xlabel_fs, self._apply_xlabel)

        self.var_ylabel = tk.StringVar()
        self.var_ylabel_fs = tk.DoubleVar(value=11)
        self._row_text_fs(lf, 2, "Y label:", self.var_ylabel, self.var_ylabel_fs, self._apply_ylabel)

        tk.Label(lf, text="Font:", bg=bg, font=('Arial', 9)).grid(row=3, column=0, sticky='e', padx=2, pady=2)
        self.var_font = tk.StringVar()
        families = sorted({f.name for f in fm.fontManager.ttflist})
        self.cb_font = ttk.Combobox(lf, values=families, textvariable=self.var_font,
                                    width=20, state='readonly')
        self.cb_font.grid(row=3, column=1, columnspan=2, sticky='w', padx=2)
        self.cb_font.bind('<<ComboboxSelected>>', lambda e: self._apply_font())

        tk.Label(lf, text="Numeri assi:", bg=bg, font=('Arial', 9)).grid(row=4, column=0, sticky='e', padx=2, pady=2)
        self.var_tick = tk.DoubleVar(value=10)
        sp_tick = tk.Spinbox(lf, from_=4, to=30, increment=1, width=5, textvariable=self.var_tick,
                             command=self._apply_ticks)
        sp_tick.grid(row=4, column=1, sticky='w', padx=2)
        sp_tick.bind('<Return>', lambda e: self._apply_ticks())        # anche digitando + Invio
        sp_tick.bind('<FocusOut>', lambda e: self._apply_ticks())

        tk.Label(lf, text="Etichette nel grafico:", bg=bg, font=('Arial', 9)).grid(
            row=5, column=0, sticky='e', padx=2, pady=2)
        self.var_intext = tk.DoubleVar(value=8)
        sp_intext = tk.Spinbox(lf, from_=4, to=30, increment=1, width=5, textvariable=self.var_intext,
                               command=self._apply_intext_fontsize)
        sp_intext.grid(row=5, column=1, sticky='w', padx=2)
        sp_intext.bind('<Return>', lambda e: self._apply_intext_fontsize())
        sp_intext.bind('<FocusOut>', lambda e: self._apply_intext_fontsize())
        tk.Label(lf, text="(es. etichette campioni/punti)", bg=bg, font=('Arial', 8), fg='#555').grid(
            row=5, column=2, sticky='w', padx=2)
        tk.Button(lf, text="Nuova etichetta di testo...", command=self._new_text).grid(
            row=6, column=0, columnspan=3, sticky='w', padx=6, pady=(4, 0))
        tk.Label(lf, text="Etichette di testo: trascina per spostare, doppio clic per modificare il testo, "
                          "clic destro per colore, dimensione ed elimina.",
                 bg=bg, font=('Arial', 8), fg='#555', justify='left', wraplength=340).grid(
            row=7, column=0, columnspan=3, sticky='w', padx=6, pady=(0, 4))

        # --- Dimensione figura (fissa, per paper) ---
        lfs = tk.LabelFrame(t_fig, text="Dimensione figura (cm)", bg=bg, font=('Arial', 9, 'bold'))
        lfs.pack(fill=tk.X, padx=8, pady=6)
        tk.Label(lfs, text="Larg.:", bg=bg, font=('Arial', 9)).grid(row=0, column=0, sticky='e', pady=2)
        self.var_w_cm = tk.StringVar()
        e_w = tk.Entry(lfs, width=7, textvariable=self.var_w_cm)
        e_w.grid(row=0, column=1, padx=2)
        tk.Label(lfs, text="Alt.:", bg=bg, font=('Arial', 9)).grid(row=0, column=2, sticky='e')
        self.var_h_cm = tk.StringVar()
        e_h = tk.Entry(lfs, width=7, textvariable=self.var_h_cm)
        e_h.grid(row=0, column=3, padx=2)
        for _e in (e_w, e_h):                                # Invio applica la dimensione
            _e.bind('<Return>', lambda ev: self._apply_figsize())
            _e.bind('<FocusOut>', lambda ev: self._apply_figsize())
        tk.Button(lfs, text="Applica", command=self._apply_figsize,
                  font=('Arial', 8)).grid(row=0, column=4, padx=4)
        tk.Label(lfs, text="DPI schermo:", bg=bg, font=('Arial', 9)).grid(row=1, column=0, sticky='e', pady=2)
        self.var_dpi = tk.IntVar(value=130)
        sp_dpi = tk.Spinbox(lfs, from_=50, to=600, increment=1, width=6, textvariable=self.var_dpi,
                            command=self._apply_display_dpi)
        sp_dpi.grid(row=1, column=1, sticky='w', padx=2)
        sp_dpi.bind('<Return>', lambda e: self._apply_display_dpi())   # anche digitando + Invio
        sp_dpi.bind('<FocusOut>', lambda e: self._apply_display_dpi())
        tk.Button(lfs, text="Adatta", command=self._fit_to_canvas, font=('Arial', 8)).grid(
                 row=1, column=2, sticky='w', padx=2)
        tk.Button(lfs, text="1:1", command=self._apply_dpi_1to1, font=('Arial', 8)).grid(
                 row=1, column=3, sticky='w', padx=2)
        tk.Button(lfs, text="Calibra…", command=self._calibra_schermo, font=('Arial', 8)).grid(
                 row=1, column=4, sticky='w', padx=2)
        tk.Label(lfs, text="DPI = solo visualizzazione. Adatta = riempi il pannello; "
                           "1:1/Calibra = dimensione fisica reale in cm.",
                 bg=bg, font=('Arial', 8), fg='#555', wraplength=340, justify=tk.LEFT).grid(
                 row=2, column=0, columnspan=5, sticky='w')
        self.var_tight = tk.BooleanVar(value=True)
        tk.Checkbutton(lfs, text="Export: taglia margini (bbox tight)", variable=self.var_tight,
                       bg=bg, font=('Arial', 8)).grid(row=3, column=0, columnspan=5, sticky='w', pady=(2, 0))
        tk.Label(lfs, text="Dimensione in cm = dimensione dell'export (a 300 dpi).",
                 bg=bg, font=('Arial', 8), fg='#555', wraplength=340, justify=tk.LEFT).grid(
                 row=4, column=0, columnspan=5, sticky='w')

        # --- Scala & griglia ---
        lf2 = tk.LabelFrame(t_axes, text="Scala & griglia", bg=bg, font=('Arial', 9, 'bold'))
        lf2.pack(fill=tk.X, padx=8, pady=6)
        tk.Label(lf2, text="X scale:", bg=bg, font=('Arial', 9)).grid(row=0, column=0, sticky='e', padx=2, pady=2)
        self.var_xscale = tk.StringVar(value='linear')
        cbx = ttk.Combobox(lf2, values=['linear', 'log'], textvariable=self.var_xscale, width=8, state='readonly')
        cbx.grid(row=0, column=1, sticky='w', padx=2)
        cbx.bind('<<ComboboxSelected>>', lambda e: self._apply_scale('x'))
        tk.Label(lf2, text="Y scale:", bg=bg, font=('Arial', 9)).grid(row=0, column=2, sticky='e', padx=2)
        self.var_yscale = tk.StringVar(value='linear')
        cby = ttk.Combobox(lf2, values=['linear', 'log'], textvariable=self.var_yscale, width=8, state='readonly')
        cby.grid(row=0, column=3, sticky='w', padx=2)
        cby.bind('<<ComboboxSelected>>', lambda e: self._apply_scale('y'))
        self.var_grid = tk.BooleanVar(value=True)
        tk.Checkbutton(lf2, text="Griglia", variable=self.var_grid, bg=bg, font=('Arial', 9),
                       command=self._apply_grid).grid(row=1, column=0, columnspan=2, sticky='w', pady=2)

        tk.Label(lf2, text="Passo tick X:", bg=bg, font=('Arial', 9)).grid(row=2, column=0, sticky='e', padx=2, pady=2)
        self.var_tick_step_x = tk.StringVar()
        e_step_x = tk.Entry(lf2, width=6, textvariable=self.var_tick_step_x)
        e_step_x.grid(row=2, column=1, sticky='w', padx=2)
        tk.Label(lf2, text="Y:", bg=bg, font=('Arial', 9)).grid(row=2, column=2, sticky='e', padx=2)
        self.var_tick_step_y = tk.StringVar()
        e_step_y = tk.Entry(lf2, width=6, textvariable=self.var_tick_step_y)
        e_step_y.grid(row=2, column=3, sticky='w', padx=2)
        for _e in (e_step_x, e_step_y):        # indipendenti: X e Y possono avere passi diversi
            _e.bind('<Return>', lambda ev: self._apply_tick_step())
            _e.bind('<FocusOut>', lambda ev: self._apply_tick_step())
        tk.Label(lf2, text="(vuoto = auto)", bg=bg, font=('Arial', 8),
                 fg='#555').grid(row=3, column=0, columnspan=4, sticky='w', padx=2)

        # --- Limiti assi ---
        lf3 = tk.LabelFrame(t_axes, text="Limiti assi (vuoto = auto)", bg=bg, font=('Arial', 9, 'bold'))
        lf3.pack(fill=tk.X, padx=8, pady=6)
        self.var_xmin, self.var_xmax = tk.StringVar(), tk.StringVar()
        self.var_ymin, self.var_ymax = tk.StringVar(), tk.StringVar()
        tk.Label(lf3, text="X:", bg=bg, font=('Arial', 9)).grid(row=0, column=0, sticky='e')
        tk.Label(lf3, text="Y:", bg=bg, font=('Arial', 9)).grid(row=1, column=0, sticky='e')
        for (r, c, var) in ((0, 1, self.var_xmin), (0, 2, self.var_xmax),
                            (1, 1, self.var_ymin), (1, 2, self.var_ymax)):
            en = tk.Entry(lf3, width=8, textvariable=var)
            en.grid(row=r, column=c, padx=2, pady=2)
            en.bind('<Return>', lambda e: self._apply_limits())     # Invio applica i limiti
            en.bind('<FocusOut>', lambda e: self._apply_limits())
        tk.Button(lf3, text="Applica limiti", command=self._apply_limits,
                  font=('Arial', 8)).grid(row=0, column=3, rowspan=2, padx=4)

        # --- Legenda ---
        lf4 = tk.LabelFrame(t_leg, text="Legenda", bg=bg, font=('Arial', 9, 'bold'))
        lf4.pack(fill=tk.X, padx=8, pady=6)
        self.var_legend = tk.BooleanVar(value=True)
        tk.Checkbutton(lf4, text="Mostra", variable=self.var_legend, bg=bg, font=('Arial', 9),
                       command=self._apply_legend).grid(row=0, column=0, sticky='w')
        tk.Label(lf4, text="Size:", bg=bg, font=('Arial', 9)).grid(row=0, column=1, sticky='e')
        self.var_leg_fs = tk.DoubleVar(value=8)
        sp_leg = tk.Spinbox(lf4, from_=4, to=24, increment=1, width=4, textvariable=self.var_leg_fs,
                            command=self._apply_legend)
        sp_leg.grid(row=0, column=2, sticky='w', padx=2)
        sp_leg.bind('<Return>', lambda e: self._apply_legend())        # anche digitando + Invio
        sp_leg.bind('<FocusOut>', lambda e: self._apply_legend())
        tk.Label(lf4, text="Loc:", bg=bg, font=('Arial', 9)).grid(row=1, column=0, sticky='e')
        self.var_leg_loc = tk.StringVar(value='best')
        cbl = ttk.Combobox(lf4, values=LEGEND_LOCS, textvariable=self.var_leg_loc, width=14, state='readonly')
        cbl.grid(row=1, column=1, columnspan=2, sticky='w', padx=2, pady=2)
        cbl.bind('<<ComboboxSelected>>', lambda e: self._apply_legend())
        self.var_leg_frame = tk.BooleanVar(value=True)
        tk.Checkbutton(lf4, text="Frame", variable=self.var_leg_frame, bg=bg, font=('Arial', 9),
                       command=self._apply_legend_frame).grid(row=2, column=0, sticky='w')
        tk.Button(lf4, text="Colore...", font=('Arial', 8), command=self._legend_frame_color
                  ).grid(row=2, column=1, sticky='w', padx=2)
        tk.Label(lf4, text="Width:", bg=bg, font=('Arial', 9)).grid(row=2, column=2, sticky='e')
        self.var_leg_fw = tk.DoubleVar(value=0.8)
        sp_fw = tk.Spinbox(lf4, from_=0.1, to=5, increment=0.1, width=4, textvariable=self.var_leg_fw,
                           command=self._apply_legend_frame)
        sp_fw.grid(row=2, column=3, sticky='w', padx=2)
        sp_fw.bind('<Return>', lambda e: self._apply_legend_frame())
        sp_fw.bind('<FocusOut>', lambda e: self._apply_legend_frame())

        # --- Linea selezionata ---
        lf5 = tk.LabelFrame(t_lines, text="Linea selezionata", bg=bg, font=('Arial', 9, 'bold'))
        lf5.pack(fill=tk.X, padx=8, pady=6)
        tk.Label(lf5, text="Linea:", bg=bg, font=('Arial', 9)).grid(row=0, column=0, sticky='e', pady=2)
        self.var_line = tk.StringVar()
        self.cb_line = ttk.Combobox(lf5, textvariable=self.var_line, width=26, state='readonly')
        self.cb_line.grid(row=0, column=1, columnspan=3, sticky='w', padx=2)
        self.cb_line.bind('<<ComboboxSelected>>', lambda e: self._on_line_select())

        tk.Label(lf5, text="Label:", bg=bg, font=('Arial', 9)).grid(row=1, column=0, sticky='e')
        self.var_line_label = tk.StringVar()
        e_lbl = tk.Entry(lf5, width=22, textvariable=self.var_line_label)
        e_lbl.grid(row=1, column=1, columnspan=3, sticky='w', padx=2, pady=2)
        e_lbl.bind('<Return>', lambda e: self._apply_line_label())
        e_lbl.bind('<FocusOut>', lambda e: self._apply_line_label())

        tk.Label(lf5, text="Colore:", bg=bg, font=('Arial', 9)).grid(row=2, column=0, sticky='e')
        self.swatch = tk.Label(lf5, text="   ", bg='#cccccc', relief=tk.SUNKEN, width=4)
        self.swatch.grid(row=2, column=1, sticky='w', padx=2)
        tk.Button(lf5, text="Scegli...", command=self._pick_color, font=('Arial', 8)).grid(row=2, column=2, sticky='w')

        tk.Label(lf5, text="Spessore:", bg=bg, font=('Arial', 9)).grid(row=3, column=0, sticky='e', pady=2)
        self.var_line_lw = tk.DoubleVar(value=1.5)
        sp_lw = tk.Spinbox(lf5, from_=0.2, to=10, increment=0.2, width=5, textvariable=self.var_line_lw,
                           command=self._apply_line_style)
        sp_lw.grid(row=3, column=1, sticky='w', padx=2)
        sp_lw.bind('<Return>', lambda e: self._apply_line_style())     # anche digitando + Invio
        sp_lw.bind('<FocusOut>', lambda e: self._apply_line_style())
        tk.Label(lf5, text="Stile:", bg=bg, font=('Arial', 9)).grid(row=3, column=2, sticky='e')
        self.var_line_ls = tk.StringVar(value='-')
        cbs = ttk.Combobox(lf5, values=LINESTYLES, textvariable=self.var_line_ls, width=5, state='readonly')
        cbs.grid(row=3, column=3, sticky='w', padx=2)
        cbs.bind('<<ComboboxSelected>>', lambda e: self._apply_line_style())

        # --- Data of the selected line (simple maths) ---
        lf6 = tk.LabelFrame(t_lines, text="Dati (linea selezionata)", bg=bg, font=('Arial', 9, 'bold'))
        lf6.pack(fill=tk.X, padx=8, pady=6)
        self.var_op = tk.StringVar(value=DATA_OPS[0])
        ttk.Combobox(lf6, values=DATA_OPS, textvariable=self.var_op, width=26, state='readonly'
                     ).grid(row=0, column=0, columnspan=3, sticky='w', padx=2, pady=2)
        tk.Label(lf6, text="Valore:", bg=bg, font=('Arial', 9)).grid(row=1, column=0, sticky='e')
        self.var_op_val = tk.StringVar(value='1')
        e_op = tk.Entry(lf6, width=9, textvariable=self.var_op_val)
        e_op.grid(row=1, column=1, sticky='w', padx=2)
        e_op.bind('<Return>', lambda e: self._apply_data_op())
        self.var_op_all = tk.BooleanVar(value=False)
        tk.Checkbutton(lf6, text="Tutte le linee", variable=self.var_op_all, bg=bg,
                       font=('Arial', 9)).grid(row=1, column=2, sticky='w')
        tk.Button(lf6, text="Applica", command=self._apply_data_op, font=('Arial', 8)
                  ).grid(row=2, column=0, sticky='we', padx=2, pady=2)
        tk.Button(lf6, text="Annulla", command=self._undo_data_op, font=('Arial', 8)
                  ).grid(row=2, column=1, sticky='we', padx=2, pady=2)

        # --- Stile Origin ---
        of = tk.LabelFrame(t_fig, text="Stile Origin", bg=bg, font=('Arial', 9, 'bold'))
        of.pack(fill=tk.X, padx=8, pady=(8, 0))
        tk.Label(of, text="Layout:", bg=bg, font=('Arial', 9)).grid(row=0, column=0, sticky='e', pady=2)
        self._layout_map = {'Colonna singola (4:3)': 'single', 'Doppia colonna (16:9)': 'double'}
        self.var_layout = tk.StringVar(value='Colonna singola (4:3)')
        ttk.Combobox(of, values=list(self._layout_map), textvariable=self.var_layout,
                     width=20, state='readonly').grid(row=0, column=1, sticky='w', padx=2)
        tk.Button(of, text="Applica stile Origin", command=self._apply_origin_style,
                  bg='#fff0d0', font=('Arial', 9, 'bold')).grid(row=1, column=0, columnspan=2,
                                                                 sticky='we', padx=2, pady=(4, 4))

        # --- Salvataggi ---
        bf = tk.Frame(self._ctrl_bottom, bg=bg)
        bf.pack(fill=tk.X, padx=8, pady=10)
        tk.Button(bf, text="Save pickle", command=self.salva_pickle,
                  bg='#e8f5e9').pack(side=tk.LEFT, expand=True, fill=tk.X, padx=2)
        tk.Button(bf, text="Export image", command=self.esporta_immagine,
                  bg='#dce8f5').pack(side=tk.LEFT, expand=True, fill=tk.X, padx=2)

        self.hint = tk.Label(self._ctrl_bottom, text="Apri un .fig.pickle (menu File o drag&drop).",
                             bg=bg, font=('Arial', 8), fg='#555', wraplength=360, justify=tk.LEFT)
        self.hint.pack(fill=tk.X, padx=10, pady=4)

    def _row_text_fs(self, parent, row, label, var_text, var_fs, handler):
        """Riga con Entry di testo + Spinbox fontsize + apply su Return/change."""
        bg = '#f0f4f7'
        tk.Label(parent, text=label, bg=bg, font=('Arial', 9)).grid(row=row, column=0, sticky='e', padx=2, pady=2)
        e = tk.Entry(parent, width=20, textvariable=var_text)
        e.grid(row=row, column=1, sticky='w', padx=2)
        e.bind('<Return>', lambda ev: handler())
        e.bind('<FocusOut>', lambda ev: handler())
        sp = tk.Spinbox(parent, from_=4, to=40, increment=1, width=4, textvariable=var_fs,
                        command=handler)
        sp.grid(row=row, column=2, sticky='w', padx=2)
        sp.bind('<Return>', lambda ev: handler())        # anche digitando + Invio
        sp.bind('<FocusOut>', lambda ev: handler())

    # ==================================================================
    # CARICAMENTO / SALVATAGGIO
    # ==================================================================
    def _on_drop(self, event):
        files = self.root.tk.splitlist(event.data)
        if files:
            self.carica(files[0].strip('{}'))

    def apri_dialog(self):
        path = filedialog.askopenfilename(
            filetypes=[("Matplotlib Figure (pickle)", "*.pickle *.pkl"), ("All Files", "*.*")])
        if path:
            self.carica(path)

    def carica(self, path):
        try:
            with open(path, 'rb') as f:
                fig = pickle.load(f)
        except Exception as e:
            traceback.print_exc()
            messagebox.showerror("Open", f"Impossibile aprire il pickle:\n{e}")
            return
        self._embed(fig, title=os.path.basename(path), path=path)

    def carica_figura(self, fig, title="(figura corrente)"):
        """Carica un oggetto Figure già in memoria (es. aperto da KleistekManager
        sulla figura corrente) invece di leggerlo da un pickle su disco."""
        self._embed(fig, title=title, path=None)

    # ------------------------------------------------------------------
    # SEVERAL PLOTS in one figure: self.ax is the one the controls act on
    # ------------------------------------------------------------------
    def _data_axes(self):
        """The plots of the figure (colour bars left out)."""
        if self.fig is None:
            return []
        return [a for a in self.fig.axes if not hasattr(a, '_colorbar')] or list(self.fig.axes)

    def _legends(self):
        return [a.get_legend() for a in (self.fig.axes if self.fig is not None else []) if a.get_legend() is not None]

    def _update_axes_bar(self):
        axes = self._data_axes()
        if len(axes) < 2:
            self.f_axes_bar.pack_forget()
            return
        names = [f"{i}: {a.get_title() or a.get_ylabel() or a.get_xlabel() or 'senza titolo'}" for i, a in enumerate(axes, 1)]
        self.cb_axes['values'] = names
        self.cb_axes.current(axes.index(self.ax) if self.ax in axes else 0)
        self.f_axes_bar.pack(side=tk.TOP, fill=tk.X, before=self._nb)

    def _select_axes(self, ax):
        """Make `ax` the plot the controls act on, and show its values in them."""
        if ax is None or ax is self.ax or ax not in self._data_axes():
            return
        self.ax = ax
        self._sync_controls_from_fig()
        self._update_axes_bar()

    def _axes_press(self, event):
        """A click in a plot selects it. Connected before the legend and label handlers, which then act on it."""
        if event.inaxes is not None:
            self._select_axes(event.inaxes)

    def _embed(self, fig, title, path):
        if not getattr(fig, 'axes', None):
            messagebox.showerror("Open", "La figura non contiene assi.")
            return

        # Sostituisci il canvas
        if self._canvas_window is not None:
            self.scroll.delete(self._canvas_window)
            self._canvas_window = None
        if self.canvas is not None:
            self.canvas.get_tk_widget().destroy()
        if self.toolbar is not None:
            self.toolbar.destroy()

        self.fig = fig
        self.ax = self._data_axes()[0]
        self._data_undo = []
        for a in fig.axes:   # before any layout: a stale pixel offset puts the legend outside the figure and breaks tight_layout
            if a.get_legend() is not None:
                self._release_legend_offset(a.get_legend())
        # Sorgente di verità della dimensione di EXPORT (pollici = cm/2.54): non
        # dipende dal dpi di visualizzazione né dalle dimensioni del widget.
        self._export_in = tuple(self.fig.get_size_inches())
        self.fig.set_dpi(self._display_dpi)
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.scroll)
        tkw = self.canvas.get_tk_widget()
        # Il widget del grafico vive dentro il Canvas scrollabile a dimensione fissa
        # (impostata da noi): ridimensionare la FINESTRA non lo tocca (compaiono le
        # scrollbar). Il <Configure> resta collegato, così quando siamo NOI a
        # cambiare la dimensione del widget (cambio dpi) matplotlib ridisegna
        # correttamente il buffer e non taglia la figura.
        self._canvas_window = self.scroll.create_window(0, 0, window=tkw, anchor='nw')
        self.toolbar = NavigationToolbar2Tk(self.canvas, self.f_toolbar)
        # I tick label vengono rigenerati a ogni ridisegno: riapplica lì la famiglia font
        self.canvas.mpl_connect('draw_event', self._reapply_tick_font)
        # Rete di sicurezza per il drag della legenda (set_draggable): il canvas
        # vive dentro un Canvas Tk scrollabile con la toolbar accanto, e se il
        # rilascio del mouse avviene fuori dal widget del grafico (es. sopra la
        # toolbar, o appena fuori bordo) matplotlib non riceve mai il
        # button_release_event corrispondente. Il drag interno resta "armato"
        # (got_artist=True) e la legenda continua a seguire il mouse a ogni
        # movimento successivo, anche senza tenere premuto alcun tasto. Forziamo
        # lo stop qui su qualunque rilascio o uscita dall'area del grafico.
        self.canvas.mpl_connect('button_release_event', self._stop_legend_drag)
        self.canvas.mpl_connect('figure_leave_event', self._stop_legend_drag)
        # In questo layout (canvas Agg dentro un Canvas Tk scrollabile) il
        # pick_event di matplotlib arma il drag della legenda (got_artist=True)
        # anche per click ben fuori dal suo riquadro — verificato tracciando
        # Legend.contains(), che nel controllo diretto risulta False mentre
        # on_pick scatta comunque. Ricontrolliamo qui col nostro hit-test,
        # SUBITO dopo il pick (stesso giro di 'button_press_event', prima di
        # qualunque 'motion_notify_event'), e disarmiamo se il click non era
        # davvero sulla legenda.
        self.canvas.mpl_connect('button_press_event', self._axes_press)
        self.canvas.mpl_connect('button_press_event', self._guard_legend_drag)
        # Free text labels (ax.texts) as objects: drag, double click, right click. Connected after the legend
        # guard on purpose (see _texts_press).
        self._txt_drag = None
        self.canvas.mpl_connect('button_press_event', self._texts_press)
        self.canvas.mpl_connect('motion_notify_event', self._texts_motion)
        self.canvas.mpl_connect('button_release_event', self._texts_release)
        self.canvas.mpl_connect('figure_leave_event', self._texts_release)

        self._path = path
        self.root.title(f"Plot Editor — {title}")
        self._relayout()
        self._resize_canvas_to_figure()
        for leg in self._legends():       # every legend is draggable, not only the one of the selected plot
            self._release_legend_offset(leg)
            leg.set_draggable(True)
        self._sync_controls_from_fig()
        self._update_axes_bar()
        self.root.after(60, self._fit_to_canvas)   # all'apertura: massimizza nel canvas

    def _relayout(self):
        """Impagina la figura. Il GRAFICO (assi + etichette) occupa la dimensione di
        export `self._export_in` (senza titolo). Un eventuale TITOLO viene aggiunto
        SOPRA facendo crescere l'altezza della figura, senza rimpicciolire il grafico
        (nei paper il titolo non si mette: è un extra che non conta nell'altezza).
        Salva in `self._fig_in` la dimensione effettiva risultante."""
        if self.fig is None or self._export_in is None:
            self._fig_in = tuple(self.fig.get_size_inches()) if self.fig else None
            return
        w_in, h_in = self._export_in
        if len(self._data_axes()) > 1:
            self.fig.set_size_inches(w_in, h_in)
            try:
                self.fig.subplots_adjust(left=0.125, right=0.9, bottom=0.11, top=0.88, wspace=0.2, hspace=0.2)
                self.fig.tight_layout()
            except Exception:
                pass
            self._fig_in = tuple(self.fig.get_size_inches())
            return
        ax = self.ax
        had_title = bool(ax.get_title().strip())
        # 1) layout del grafico ESCLUDENDO il titolo (nascosto, così non riserva spazio
        #    e non ne perde il fontsize), alla dimensione di export
        ax.title.set_visible(False)
        self.fig.set_size_inches(w_in, h_in)
        try:
            self.fig.subplots_adjust(left=0.125, right=0.9, bottom=0.11, top=0.88,
                                     wspace=0.2, hspace=0.2)
            self.fig.tight_layout()
        except Exception:
            pass
        # 2) se c'è un titolo, cresci in altezza e tieni gli assi dov'erano
        if had_title:
            pos = ax.get_position()
            left_in, bot_in = pos.x0 * w_in, pos.y0 * h_in
            aw_in, ah_in = pos.width * w_in, pos.height * h_in
            ax.title.set_visible(True)
            try:
                self.canvas.draw()
                th_in = ax.title.get_window_extent(
                    renderer=self.canvas.get_renderer()).height / self.fig.dpi + 0.06
            except Exception:
                th_in = ax.title.get_fontsize() / 72 * 1.7
            new_h = h_in + th_in
            self.fig.set_size_inches(w_in, new_h)
            ax.set_position([left_in / w_in, bot_in / new_h, aw_in / w_in, ah_in / new_h])
        self._fig_in = tuple(self.fig.get_size_inches())

    def _center_canvas(self, event=None):
        """Centra il grafico (orizzontalmente e verticalmente) nell'area scrollabile;
        se il grafico è più grande del pannello compaiono le scrollbar."""
        if self._canvas_window is None or self.fig is None:
            return
        fin = getattr(self, '_fig_in', None) or tuple(self.fig.get_size_inches())
        w_px = int(round(fin[0] * self.fig.dpi))
        h_px = int(round(fin[1] * self.fig.dpi))
        vw, vh = self.scroll.winfo_width(), self.scroll.winfo_height()
        x = max((vw - w_px) // 2, 0)
        y = max((vh - h_px) // 2, 0)
        self.scroll.coords(self._canvas_window, x, y)
        self.scroll.configure(scrollregion=(0, 0, max(vw, w_px), max(vh, h_px)))

    def _resize_canvas_to_figure(self):
        """Dimensiona il widget a pixel = pollici(figura) x dpi(visualizzazione) e
        ricentra. La figura è già impaginata da `_relayout`."""
        if self.fig is None or self.canvas is None:
            return
        fin = getattr(self, '_fig_in', None) or tuple(self.fig.get_size_inches())
        self.fig.set_size_inches(*fin)   # riafferma (anti-deriva da <Configure>)
        w_px = int(round(fin[0] * self.fig.dpi))
        h_px = int(round(fin[1] * self.fig.dpi))
        tkw = self.canvas.get_tk_widget()
        tkw.config(width=w_px, height=h_px)
        if self._canvas_window is not None:
            self.scroll.itemconfigure(self._canvas_window, width=w_px, height=h_px)
        self._center_canvas()
        self.canvas.draw()

    def _apply_display_dpi(self):
        """Cambia il dpi di sola visualizzazione (non tocca la dimensione in cm né
        l'export a 300 dpi)."""
        try:
            d = int(self.var_dpi.get())
        except (ValueError, tk.TclError):
            return
        d = max(50, min(600, d))
        self._display_dpi = d
        if self.fig is not None:
            self.fig.set_dpi(d)
            self._resize_canvas_to_figure()

    def _fit_to_canvas(self):
        """Massimizza la figura nel pannello (come Origin): sceglie il dpi di
        visualizzazione perché la figura riempia il canvas mantenendo l'aspect.
        Ridimensionando poi la finestra compaiono le scrollbar (nessuna distorsione)."""
        if self.fig is None:
            return
        fin = getattr(self, '_fig_in', None) or tuple(self.fig.get_size_inches())
        self.scroll.update_idletasks()
        vw, vh = self.scroll.winfo_width(), self.scroll.winfo_height()
        if vw < 20 or vh < 20:          # pannello non ancora dimensionato: riprova
            self.root.after(60, self._fit_to_canvas)
            return
        dpi = min(vw / fin[0], vh / fin[1]) * 0.97
        dpi = max(50, min(600, dpi))
        self.var_dpi.set(int(round(dpi)))
        self._apply_display_dpi()

    def _apply_dpi_1to1(self):
        """Imposta il dpi di visualizzazione al PPI reale del monitor: così a schermo
        la figura ha la sua dimensione fisica (9 cm ≈ 9 cm) e i corpi in punti sono
        alla dimensione reale. Usa il PPI calibrato se disponibile (più affidabile del
        DPI logico di Tk, che con schermi densi / scaling di Windows sbaglia)."""
        if self._screen_ppi:
            dpi = self._screen_ppi
        else:
            try:
                dpi = self.root.winfo_fpixels('1i')
            except Exception:
                dpi = 96
        self.var_dpi.set(max(50, min(600, int(round(dpi)))))
        self._apply_display_dpi()

    def _set_screen_ppi(self, ppi):
        self._screen_ppi = ppi
        self.var_dpi.set(max(50, min(600, int(round(ppi)))))
        self._apply_display_dpi()

    def _calibra_schermo(self):
        """Calibrazione 1:1 per vedere la figura alla dimensione fisica reale.

        Il PPI reale del monitor non è leggibile dal sistema (Tk riporta 96 finti),
        quindi si ricava in due modi:
          - dalla DIAGONALE (pollici) + la risoluzione vera dello schermo;
          - col RIGHELLO su una barra di lunghezza nota (immune allo scaling)."""
        win = tk.Toplevel(self.root)
        win.title("Calibrazione 1:1")
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()

        # --- metodo diagonale ---
        f1 = tk.LabelFrame(win, text="Da diagonale schermo", padx=10, pady=8)
        f1.pack(fill=tk.X, padx=12, pady=(12, 6))
        tk.Label(f1, text=f"Risoluzione rilevata: {sw}×{sh} px").grid(row=0, column=0, columnspan=3, sticky='w')
        tk.Label(f1, text="Diagonale (pollici):").grid(row=1, column=0, sticky='e', pady=4)
        var_diag = tk.StringVar(value='15.6')
        tk.Entry(f1, width=8, textvariable=var_diag).grid(row=1, column=1, padx=4)

        def usa_diag(*_):
            try:
                diag = float(var_diag.get().replace(',', '.'))
            except ValueError:
                return
            if diag <= 0:
                return
            self._set_screen_ppi((sw ** 2 + sh ** 2) ** 0.5 / diag)
            win.destroy()
        tk.Button(f1, text="Usa diagonale", command=usa_diag).grid(row=1, column=2, padx=4)

        # --- metodo righello ---
        bar_px = 600
        f2 = tk.LabelFrame(win, text="Col righello (immune allo scaling)", padx=10, pady=8)
        f2.pack(fill=tk.X, padx=12, pady=6)
        tk.Label(f2, justify=tk.LEFT,
                 text="Misura con un righello la barra qui sotto e inserisci i mm.").pack(anchor='w')
        cv = tk.Canvas(f2, width=bar_px + 40, height=40, highlightthickness=0, bg='white')
        cv.pack()
        cv.create_line(20, 20, 20 + bar_px, 20, width=3)
        cv.create_line(20, 8, 20, 32, width=2)
        cv.create_line(20 + bar_px, 8, 20 + bar_px, 32, width=2)
        fr = tk.Frame(f2)
        fr.pack(anchor='w', pady=(6, 0))
        tk.Label(fr, text="Lunghezza barra (mm):").pack(side=tk.LEFT)
        var_mm = tk.StringVar()
        e = tk.Entry(fr, width=8, textvariable=var_mm)
        e.pack(side=tk.LEFT, padx=4)

        def usa_righello(*_):
            try:
                mm = float(var_mm.get().replace(',', '.'))
            except ValueError:
                return
            if mm <= 0:
                return
            self._set_screen_ppi(bar_px / (mm / 25.4))
            win.destroy()
        tk.Button(fr, text="Usa righello", command=usa_righello).pack(side=tk.LEFT, padx=4)
        e.bind('<Return>', usa_righello)
        win.transient(self.root)
        win.grab_set()

    @staticmethod
    def _release_legend_offset(leg):
        """Give the legend back to matplotlib's own placement. A click on a draggable legend freezes its box at a
        fixed PIXEL offset (DraggableOffsetBox.save_offset) that outlives the drag and goes into the pickle: on
        export at another dpi/size the legend then lands somewhere unrelated to its `loc`. Dragging also stores the
        new position in `loc`, so dropping the stale pixel offset loses nothing."""
        box = getattr(leg, '_legend_box', None)
        if box is not None and not callable(getattr(box, '_offset', None)) and hasattr(leg, '_findoffset'):
            box.set_offset(leg._findoffset)

    def _commit_legend_drag(self, leg):
        """Turn the pixel offset a drag leaves on the legend box into a real anchor (lower-left corner in axes
        fractions, borderaxespad 0), the same form _apply_legend(preserve_pos=True) uses. Without it the dropped
        position lives only in screen pixels: it is lost when the offset is released (export, save) or lands
        elsewhere at another dpi/size."""
        box = getattr(leg, '_legend_box', None)
        if box is None or callable(getattr(box, '_offset', None)):
            return
        try:
            self.canvas.draw()
            bb = leg.get_window_extent()
            x0, y0 = leg.axes.transAxes.inverted().transform((bb.x0, bb.y0))
            leg.set_bbox_to_anchor((x0, y0), transform=leg.axes.transAxes)
            leg.set_loc(3)                                   # 'lower left'
            leg.borderaxespad = 0.0
            box.set_offset(leg._findoffset)
        except Exception:
            traceback.print_exc()

    def _bake_legend(self):
        """Disattiva temporaneamente il draggable delle legende (mantenendone la
        posizione) prima di pickle/savefig: i callback del DraggableLegend non
        sono serializzabili e non servono nell'immagine. Ritorna le legende
        che erano attive, per riattivarle dopo."""
        baked = [leg for leg in self._legends() if leg.get_draggable()]
        for leg in baked:
            leg.set_draggable(False)
            self._release_legend_offset(leg)
        return baked

    def _unbake_legend(self, was):
        for leg in was or []:
            leg.set_draggable(True)

    def salva_pickle(self):
        if self.fig is None:
            return
        if not self._path:
            return self.salva_pickle_as()
        self._reapply_tick_font()   # assicura il font sui tick prima di salvare
        self._relayout()           # dimensione/impaginazione esatta (grafico + eventuale titolo)
        was = self._bake_legend()
        try:
            with open(self._path, 'wb') as f:
                pickle.dump(self.fig, f)
        except Exception as e:
            traceback.print_exc()
            messagebox.showerror("Save", f"Salvataggio fallito:\n{e}")
            return
        finally:
            self._unbake_legend(was)
        messagebox.showinfo("Save", f"Pickle salvato:\n{self._path}")

    def salva_pickle_as(self):
        if self.fig is None:
            return
        path = filedialog.asksaveasfilename(
            initialdir=self.initialdir,
            defaultextension='.fig.pickle',
            filetypes=[("Matplotlib Figure (pickle)", "*.pickle *.pkl"), ("All Files", "*.*")])
        if not path:
            return
        self._path = path
        self.salva_pickle()
        self.root.title(f"Plot Editor — {os.path.basename(path)}")

    def esporta_immagine(self):
        if self.fig is None:
            return
        path = filedialog.asksaveasfilename(
            initialdir=self.initialdir,
            defaultextension='.png',
            filetypes=[("PNG", "*.png"), ("SVG", "*.svg"), ("PDF", "*.pdf")])
        if not path:
            return
        self._reapply_tick_font()   # assicura il font sui tick prima dell'export
        self._relayout()           # dimensione/impaginazione esatta (grafico + eventuale titolo)
        was = self._bake_legend()
        savekw = {'dpi': 300}
        if self.var_tight.get():
            savekw['bbox_inches'] = 'tight'   # off = dimensione esatta in cm impostata
        try:
            self.fig.savefig(path, **savekw)
        except Exception as e:
            traceback.print_exc()
            messagebox.showerror("Export", f"Export fallito:\n{e}")
            return
        finally:
            self._unbake_legend(was)
        messagebox.showinfo("Export", f"Immagine esportata:\n{path}")

    # ==================================================================
    # SINCRONIZZAZIONE CONTROLLI <- FIGURA
    # ==================================================================
    def _sync_controls_from_fig(self):
        self._syncing = True
        ax = self.ax
        self.var_title.set(ax.get_title())
        self.var_xlabel.set(ax.get_xlabel())
        self.var_ylabel.set(ax.get_ylabel())
        self.var_title_fs.set(round(ax.title.get_size(), 1))
        self.var_xlabel_fs.set(round(ax.xaxis.label.get_size(), 1))
        self.var_ylabel_fs.set(round(ax.yaxis.label.get_size(), 1))
        ticks = ax.get_xticklabels()
        self.var_tick.set(round(ticks[0].get_size(), 1) if ticks else 10)
        in_texts = [t for t in ax.texts if t.get_text()]
        self.var_intext.set(round(in_texts[0].get_size(), 1) if in_texts else 8)
        xt = ax.get_xticks()
        self.var_tick_step_x.set(f"{xt[1] - xt[0]:g}" if len(xt) >= 2 and ax.get_xscale() == 'linear' else '')
        yt = ax.get_yticks()
        self.var_tick_step_y.set(f"{yt[1] - yt[0]:g}" if len(yt) >= 2 and ax.get_yscale() == 'linear' else '')
        # i campi cm mostrano la dimensione del GRAFICO (senza l'eventuale titolo)
        w_in, h_in = self._export_in or tuple(self.fig.get_size_inches())
        self.var_w_cm.set(f"{w_in * 2.54:.2f}")
        self.var_h_cm.set(f"{h_in * 2.54:.2f}")
        # rifletti nel dropdown il preset che combacia con la dimensione corrente:
        # così "Applica stile Origin" non cambia a sorpresa l'aspect (es. una figura
        # 16:9 che viene schiacciata a 4:3 perché il menu era rimasto su 'single').
        if origin_style is not None:
            inv = {v: k for k, v in self._layout_map.items()}
            for name, (wc, hc) in origin_style.ORIGIN_PRESETS.items():
                if (abs(w_in * 2.54 - wc) < 0.05 and abs(h_in * 2.54 - hc) < 0.05
                        and name in inv):
                    self.var_layout.set(inv[name])
                    break
        # font: da attributo figura (round-trip) o dal font corrente del titolo
        self._font_family = getattr(self.fig, '_editor_font_family', None)
        try:
            self.var_font.set(self._font_family or ax.title.get_fontname())
        except Exception:
            self.var_font.set('')
        self.var_xscale.set(ax.get_xscale())
        self.var_yscale.set(ax.get_yscale())
        self.var_grid.set(any(gl.get_visible() for gl in ax.get_xgridlines()))
        leg = ax.get_legend()
        self.var_legend.set(leg is not None)
        if leg is not None:
            if leg.get_texts():
                self.var_leg_fs.set(round(leg.get_texts()[0].get_size(), 1))
            frame = leg.get_frame()
            self.var_leg_frame.set(leg.get_frame_on())
            self.var_leg_fw.set(round(frame.get_linewidth(), 2))
            self._release_legend_offset(leg)   # pickles saved with a frozen pixel offset heal on load
            leg.set_draggable(True)   # rende trascinabile la legenda già presente (senza ricrearla)

        # limiti attuali come suggerimento
        xlo, xhi = ax.get_xlim()
        ylo, yhi = ax.get_ylim()
        self.var_xmin.set(f"{xlo:.4g}"); self.var_xmax.set(f"{xhi:.4g}")
        self.var_ymin.set(f"{ylo:.4g}"); self.var_ymax.set(f"{yhi:.4g}")

        # elenco linee
        self._line_names = []
        for i, ln in enumerate(ax.lines):
            lbl = ln.get_label()
            if lbl.startswith('_'):
                lbl = f"(senza nome {i})"
            self._line_names.append(f"{i}: {lbl}")
        self.cb_line['values'] = self._line_names
        if self._line_names:
            self.cb_line.current(0)
            self._syncing = False
            self._on_line_select()
        else:
            self._syncing = False
        self.hint.config(text=f"{len(ax.lines)} linee. Le modifiche sono live; "
                              "usa Save pickle per conservarle o Export image.")

    def _selected_line(self):
        if self.ax is None or not self.ax.lines:
            return None
        try:
            idx = int(self.var_line.get().split(':', 1)[0])
        except (ValueError, AttributeError):
            return None
        if 0 <= idx < len(self.ax.lines):
            return self.ax.lines[idx]
        return None

    def _apply_data_op(self):
        """Simple maths on the y (or x) values of the selected line, or of all lines. The values really change
        (they are saved in the pickle); Annulla undoes the operations of this session, one at a time."""
        if self.ax is None:
            return
        lines = list(self.ax.lines) if self.var_op_all.get() else [self._selected_line()]
        lines = [ln for ln in lines if ln is not None]
        if not lines:
            return
        op = self.var_op.get()
        try:
            c = float(self.var_op_val.get().replace(',', '.'))
        except ValueError:
            messagebox.showerror("Dati", "Il valore deve essere un numero.")
            return
        new = []
        for ln in lines:
            x = np.asarray(ln.get_xdata(), dtype=float)
            y = np.asarray(ln.get_ydata(), dtype=float)
            nx, ny = x, y
            if op == DATA_OPS[0]:                        # y + c
                ny = y + c
            elif op == DATA_OPS[1]:                      # y * c
                ny = y * c
            elif op == DATA_OPS[2]:                      # x + c
                nx = x + c
            elif op == DATA_OPS[3]:                      # normalise: maximum becomes c
                m = np.nanmax(np.abs(y))
                if not m:
                    messagebox.showerror("Dati", "La linea è tutta a zero: impossibile normalizzare.")
                    return
                ny = y / m * c
            elif op == DATA_OPS[4]:                      # normalise: y at x = c becomes 1
                order = np.argsort(x)
                if not (x[order][0] <= c <= x[order][-1]):
                    messagebox.showerror("Dati", f"x = {c:g} è fuori dall'intervallo della linea "
                                                 f"({x[order][0]:g}–{x[order][-1]:g}).")
                    return
                y0 = np.interp(c, x[order], y[order])
                if not y0:
                    messagebox.showerror("Dati", f"y(x = {c:g}) è zero: impossibile normalizzare.")
                    return
                ny = y / y0
            elif op == DATA_OPS[5]:                      # subtract the minimum
                ny = y - np.nanmin(y)
            new.append((ln, x, y, nx, ny))
        self._data_undo.append([(ln, x, y) for ln, x, y, _, _ in new])
        for ln, _, _, nx, ny in new:
            ln.set_data(nx, ny)
        self._rescale_after_data_op(shift_x=(op == DATA_OPS[2]))

    def _undo_data_op(self):
        if not self._data_undo:
            return
        undone = self._data_undo.pop()
        for ln, x, y in undone:
            ln.set_data(x, y)
        if undone:
            self._select_axes(undone[0][0].axes)
        self._rescale_after_data_op(shift_x=True)

    def _rescale_after_data_op(self, shift_x):
        """The data moved: refit y (and x after a shift) so the curve stays in view, and refresh the limit boxes."""
        self.ax.relim()
        self.ax.autoscale_view(scalex=shift_x, scaley=True)
        xlo, xhi = self.ax.get_xlim()
        ylo, yhi = self.ax.get_ylim()
        self.var_xmin.set(f"{xlo:.4g}"); self.var_xmax.set(f"{xhi:.4g}")
        self.var_ymin.set(f"{ylo:.4g}"); self.var_ymax.set(f"{yhi:.4g}")
        self._draw()

    def _on_line_select(self):
        ln = self._selected_line()
        if ln is None:
            return
        self._syncing = True
        lbl = ln.get_label()
        self.var_line_label.set('' if lbl.startswith('_') else lbl)
        self.var_line_lw.set(round(ln.get_linewidth(), 2))
        ls = ln.get_linestyle()
        self.var_line_ls.set(ls if ls in LINESTYLES else '-')
        try:
            hexcol = mcolors.to_hex(ln.get_color())
        except (ValueError, TypeError):
            hexcol = '#000000'
        self.swatch.config(bg=hexcol)
        self._syncing = False

    # ==================================================================
    # HANDLER (modifica -> oggetto -> redraw)
    # ==================================================================
    def _draw(self):
        if self.canvas is not None:
            self.canvas.draw_idle()

    def _apply_title(self):
        if self.ax is None or self._syncing:
            return
        self.ax.set_title(self.var_title.get(), fontsize=self.var_title_fs.get())
        # il titolo cresce SOPRA il grafico senza rimpicciolirlo: reimpagina
        self._relayout()
        self._resize_canvas_to_figure()

    def _apply_xlabel(self):
        if self.ax is None or self._syncing:
            return
        self.ax.set_xlabel(self.var_xlabel.get(), fontsize=self.var_xlabel_fs.get())
        self._draw()

    def _apply_ylabel(self):
        if self.ax is None or self._syncing:
            return
        self.ax.set_ylabel(self.var_ylabel.get(), fontsize=self.var_ylabel_fs.get())
        self._draw()

    def _apply_ticks(self):
        if self.ax is None or self._syncing:
            return
        self.ax.tick_params(axis='both', labelsize=self.var_tick.get())
        self._draw()

    def _apply_figsize(self):
        """Imposta una dimensione fissa della figura in cm e adegua il widget del
        canvas: la figura non si stira più al ridimensionamento della finestra."""
        if self.fig is None:
            return
        try:
            w_cm = float(self.var_w_cm.get().replace(',', '.'))
            h_cm = float(self.var_h_cm.get().replace(',', '.'))
        except ValueError:
            messagebox.showwarning("Dimensione", "Larghezza/altezza devono essere numeriche (cm).")
            return
        if w_cm <= 0 or h_cm <= 0:
            return
        # Se gli assi hanno un aspect ratio fisso (es. "biplot scala 1:1" nella
        # PCA GUI), il riquadro del grafico è vincolato dal rapporto x/y dei
        # dati e da UNA sola dimensione della figura (adjustable='box'): non
        # si allarga affatto cambiando solo la larghezza, lo spazio in più
        # diventa margine bianco simmetrico e il grafico sembra restringersi/
        # spostarsi. Se l'utente ha cambiato una sola delle due dimensioni,
        # scaliamo anche l'altra nella stessa proporzione così il riquadro
        # cresce davvero, invece di lasciare solo margine vuoto.
        if self.ax is not None and self.ax.get_aspect() not in ('auto', None) and self._export_in:
            old_w = self._export_in[0] * 2.54
            old_h = self._export_in[1] * 2.54
            changed_w = old_w > 0 and abs(w_cm - old_w) > 1e-6
            changed_h = old_h > 0 and abs(h_cm - old_h) > 1e-6
            if changed_w and not changed_h:
                h_cm = h_cm * (w_cm / old_w)
            elif changed_h and not changed_w:
                w_cm = w_cm * (h_cm / old_h)
            self.var_w_cm.set(f"{w_cm:.2f}")
            self.var_h_cm.set(f"{h_cm:.2f}")
        self._export_in = (w_cm / 2.54, h_cm / 2.54)   # dimensione del GRAFICO (senza titolo)
        self._relayout()
        self._resize_canvas_to_figure()

    def _apply_origin_style(self):
        """Ristiliza la figura corrente in stile Origin (box, tick interni, Arial,
        niente griglia, aspect landscape ~4:3), poi risincronizza i controlli."""
        if self.ax is None:
            return
        if origin_style is None:
            messagebox.showerror("Stile Origin", "origin_style.py non disponibile.\n"
                                 f"{globals().get('_origin_style_error', '')}")
            return
        preset = self._layout_map.get(self.var_layout.get(), 'single')
        for ax in self._data_axes():
            origin_style.applica_stile_origin(ax, self.fig, set_size=True, preset=preset)
        self._export_in = origin_style.size_inches(preset)   # dimensione del grafico (preset)
        self._sync_controls_from_fig()   # riallinea font, dimensione, numeri assi, ecc.
        self._relayout()                 # impagina (titolo escluso dall'altezza)
        self._resize_canvas_to_figure()
        self._fit_to_canvas()            # ri-massimizza nel pannello

    def _apply_font_to(self, texts):
        if not self._font_family:
            return
        for t in texts:
            t.set_fontfamily(self._font_family)

    def _reapply_tick_font(self, event=None):
        """Riapplica la famiglia font ai numeri degli assi. Agganciata a
        'draw_event' perché matplotlib rigenera i tick label a ogni ridisegno
        (zoom, cambio limiti), perdendo altrimenti la scelta del font."""
        if not self._font_family or self.ax is None:
            return
        for ax in self._data_axes():
            self._apply_font_to(list(ax.get_xticklabels()) + list(ax.get_yticklabels()))

    def _stop_legend_drag(self, event=None):
        """Forza lo stop di un drag di legenda eventualmente rimasto "armato"
        (vedi commento in _embed): senza questo, un rilascio del mouse perso
        lascia la legenda agganciata al cursore indefinitamente."""
        for leg in self._legends():
            drag = getattr(leg, '_draggable', None)
            if drag is not None and drag.got_artist:
                self._commit_legend_drag(leg)   # this handler runs before matplotlib's own release: keep the drop position
                drag.got_artist = False

    def _guard_legend_drag(self, event):
        """Veto di un drag armato per errore da pick_event su un click fuori
        dalla legenda (vedi commento in _embed)."""
        for leg in self._legends():
            drag = getattr(leg, '_draggable', None)
            if drag is not None and drag.got_artist and not leg.contains(event)[0]:
                drag.got_artist = False

    # ------------------------------------------------------------------
    # FREE TEXT LABELS (ax.texts): move, edit, colour, size, delete, add
    # ------------------------------------------------------------------
    def _navigating(self):
        """True while the toolbar's zoom or pan is active: the clicks belong to it."""
        return self.toolbar is not None and bool(self.toolbar.mode)

    def _disarm_legend_drag(self):
        """Cancel a legend drag that matplotlib's pick_event armed for this click (same as _guard_legend_drag)."""
        for leg in self._legends():
            drag = getattr(leg, '_draggable', None)
            if drag is not None and drag.got_artist:
                drag.got_artist = False

    def _hit_text(self, event):
        """The free text label under the mouse, or None. The test is on the label's box on the screen, widened by 4
        px so that a small label is easy to grab; of overlapping labels the one drawn last (highest zorder, then
        latest created) wins."""
        if self.ax is None or self.canvas is None or event.x is None or event.y is None:
            return None
        renderer = self.canvas.get_renderer()
        for _, t in sorted(enumerate(self.ax.texts), key=lambda it: (it[1].get_zorder(), it[0]), reverse=True):
            if not t.get_visible() or not t.get_text():     # empty = the anchor of an arrow (ax.annotate(''))
                continue
            try:
                bb = t.get_window_extent(renderer)
            except Exception:
                continue
            if bb.width > 0 and bb.x0 - 4 <= event.x <= bb.x1 + 4 and bb.y0 - 4 <= event.y <= bb.y1 + 4:
                return t
        return None

    def _text_transform(self, t):
        """The transform of the coordinates `t` is positioned in (data, axes, ...); an Annotation's text has its own."""
        if isinstance(t, mtext.Annotation):
            try:
                return t._get_xy_transform(self.canvas.get_renderer(), t.anncoords)
            except Exception:
                pass
        return t.get_transform()

    def _texts_press(self, event):
        self._txt_drag = None
        if self.ax is None or self._navigating() or event.button not in (1, 3):
            return
        leg = self.ax.get_legend()
        if leg is not None and leg.contains(event)[0]:      # the legend is drawn above the labels: it keeps the click
            return
        t = self._hit_text(event)
        if t is None:
            return
        self._disarm_legend_drag()                           # the click is on a label, not on the legend
        if event.button == 3:
            self._text_menu(t, event)
        elif event.dblclick:
            self._text_edit(t)
        else:
            # work on the screen and convert back with the label's own inverse transform: it moves the same in
            # data and in axes coordinates; the grab offset keeps the label from jumping to the pointer
            ax_, ay_ = self._text_transform(t).transform(t.get_position())
            self._txt_drag = dict(text=t, dx=ax_ - event.x, dy=ay_ - event.y, x0=event.x, y0=event.y, moved=False)

    def _texts_motion(self, event):
        d = self._txt_drag
        if d is None or event.x is None or event.y is None:
            return
        if event.button is None:                             # the release was lost (left the widget): stop
            self._txt_drag = None
            return
        if not d['moved'] and abs(event.x - d['x0']) + abs(event.y - d['y0']) < 3:
            return
        d['moved'] = True
        t = d['text']
        pos = tuple(self._text_transform(t).inverted().transform((event.x + d['dx'], event.y + d['dy'])))
        if isinstance(t, mtext.Annotation):
            t.xyann = pos
        else:
            t.set_position(pos)
        self._draw()

    def _texts_release(self, event=None):
        self._txt_drag = None

    def _text_menu(self, t, event):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="Modifica testo...", command=lambda: self._text_edit(t))
        m.add_command(label="Colore...", command=lambda: self._text_color(t))
        m.add_command(label="Dimensione font...", command=lambda: self._text_size(t))
        m.add_separator()
        m.add_command(label="Elimina", command=lambda: self._text_delete(t))
        gui = getattr(event, 'guiEvent', None)
        try:
            m.tk_popup(int(getattr(gui, 'x_root', self.root.winfo_pointerx())),
                       int(getattr(gui, 'y_root', self.root.winfo_pointery())))
        finally:
            m.grab_release()

    def _text_edit(self, t):
        new = simpledialog.askstring("Modifica etichetta", "Testo:", initialvalue=t.get_text(), parent=self.root)
        if new:                                              # cancel or empty: keep the label as it is
            t.set_text(new)
            self._draw()

    def _text_color(self, t):
        try:
            init = mcolors.to_hex(t.get_color())
        except (ValueError, TypeError):
            init = '#000000'
        rgb, hexcol = colorchooser.askcolor(color=init, title="Colore etichetta", parent=self.root)
        self.root.lift()
        self.root.focus_force()
        if hexcol is not None:
            t.set_color(hexcol)
            self._draw()

    def _text_size(self, t):
        size = simpledialog.askfloat("Dimensione font", "Dimensione (pt) di questa etichetta:",
                                     initialvalue=round(float(t.get_fontsize()), 1), minvalue=1, maxvalue=200,
                                     parent=self.root)
        if size:
            t.set_fontsize(size)
            self._draw()

    def _text_delete(self, t):
        try:
            t.remove()
        except (ValueError, NotImplementedError):
            return
        self._draw()

    def _new_text(self):
        """A new free label at the centre of the axes (axes coordinates), with the size of 'Etichette nel grafico'."""
        if self.ax is None:
            return
        s = simpledialog.askstring("Nuova etichetta di testo", "Testo:", parent=self.root)
        if not s:
            return
        t = self.ax.text(0.5, 0.5, s, transform=self.ax.transAxes, ha='center', va='center',
                         fontsize=self.var_intext.get())
        self._apply_font_to([t])
        self._draw()

    def _apply_font(self):
        if self.ax is None or self._syncing:
            return
        fam = self.var_font.get()
        if not fam:
            return
        self._font_family = fam
        if self.fig is not None:
            self.fig._editor_font_family = fam   # persiste nel pickle
        for ax in self._data_axes():
            self._apply_font_to([ax.title, ax.xaxis.label, ax.yaxis.label])
            self._apply_font_to(ax.texts)   # etichette libere nel grafico (es. campioni/punti)
            if ax.get_legend() is not None:
                self._apply_font_to(ax.get_legend().get_texts())
        self._reapply_tick_font()
        self._draw()

    def _apply_intext_fontsize(self):
        """Dimensione delle etichette 'libere' nel grafico (ax.text/annotate, es.
        nomi campione o lettere di una legenda-punti): non hanno un controllo
        dedicato come titolo/assi/tick perché sono un numero variabile di Text
        indipendenti, quindi un'unica dimensione uniforme per tutte."""
        if self.ax is None or self._syncing:
            return
        size = self.var_intext.get()
        for t in self.ax.texts:
            if t.get_text():   # esclude gli anchor vuoti delle frecce (ax.annotate(''))
                t.set_fontsize(size)
        self._draw()

    def _apply_scale(self, which):
        if self.ax is None or self._syncing:
            return
        try:
            if which == 'x':
                self.ax.set_xscale(self.var_xscale.get())
            else:
                self.ax.set_yscale(self.var_yscale.get())
        except Exception as e:
            messagebox.showwarning("Scala", f"Scala non applicabile:\n{e}")
            return
        self._draw()

    def _apply_grid(self):
        if self.ax is None or self._syncing:
            return
        self.ax.grid(self.var_grid.get())
        self._draw()

    def _apply_tick_step(self):
        """Passo dei tick maggiori, indipendente per X e Y (un campo vuoto =
        auto su quell'asse). Utile in generale (es. griglia a intervalli
        tondi); per un aspect bloccato (biplot "scala 1:1") impostare lo
        STESSO valore su entrambi allinea la griglia alla scala fisica già
        uguale — ma nulla obbliga i due passi a coincidere."""
        if self.ax is None or self._syncing:
            return
        parsed = []
        for label, var in (('X', self.var_tick_step_x), ('Y', self.var_tick_step_y)):
            txt = var.get().strip().replace(',', '.')
            if not txt:
                parsed.append(None)
                continue
            try:
                step = float(txt)
            except ValueError:
                messagebox.showwarning("Passo tick", f"Il passo {label} deve essere numerico (vuoto = automatico).")
                return
            if step <= 0:
                messagebox.showwarning("Passo tick", f"Il passo {label} deve essere positivo (vuoto = automatico).")
                return
            parsed.append(step)
        step_x, step_y = parsed
        if self.ax.get_xscale() == 'linear':
            self.ax.xaxis.set_major_locator(MultipleLocator(step_x) if step_x else AutoLocator())
        if self.ax.get_yscale() == 'linear':
            self.ax.yaxis.set_major_locator(MultipleLocator(step_y) if step_y else AutoLocator())
        self._draw()

    def _apply_limits(self):
        if self.ax is None or self._syncing:
            return
        def _parse(v):
            v = v.strip()
            return float(v) if v else None
        try:
            xlo, xhi = _parse(self.var_xmin.get()), _parse(self.var_xmax.get())
            ylo, yhi = _parse(self.var_ymin.get()), _parse(self.var_ymax.get())
        except ValueError:
            messagebox.showwarning("Limiti", "I limiti devono essere numerici (o vuoti).")
            return
        if xlo is not None or xhi is not None:
            self.ax.set_xlim(left=xlo, right=xhi)
        if ylo is not None or yhi is not None:
            self.ax.set_ylim(bottom=ylo, top=yhi)
        # a logarithmic axis narrowed to under two decades would label its minor ticks too, one over the other
        for axis, scale, lim in ((self.ax.xaxis, self.ax.get_xscale(), self.ax.get_xlim()),
                                 (self.ax.yaxis, self.ax.get_yscale(), self.ax.get_ylim())):
            if scale == 'log' and min(lim) > 0 and max(lim) / min(lim) >= 10:
                axis.set_minor_formatter(NullFormatter())
        self._draw()

    def _legend_anchor(self):
        """Posizione attuale della legenda in frazione degli assi (angolo in basso
        a sinistra), o None. Serve un renderer, quindi forza un draw."""
        leg = self.ax.get_legend() if self.ax else None
        if leg is None or self.canvas is None:
            return None
        try:
            self.canvas.draw()
            bbox = leg.get_window_extent()
            x0, y0 = self.ax.transAxes.inverted().transform((bbox.x0, bbox.y0))
            return (x0, y0)
        except Exception:
            return None

    def _apply_legend_frame(self):
        """Frame on/off and width of the legend box, applied to the existing legend."""
        leg = self.ax.get_legend() if self.ax else None
        if leg is None or self._syncing:
            return
        leg.set_frame_on(self.var_leg_frame.get())
        try:
            leg.get_frame().set_linewidth(float(self.var_leg_fw.get()))
        except (tk.TclError, ValueError):
            pass
        self._draw()

    def _legend_frame_color(self):
        leg = self.ax.get_legend() if self.ax else None
        if leg is None:
            return
        from matplotlib.colors import to_hex
        init = to_hex(leg.get_frame().get_edgecolor()[:3])
        rgb, hexcol = colorchooser.askcolor(color=init, title="Colore frame legenda", parent=self.root)
        if hexcol:
            leg.get_frame().set_edgecolor(hexcol)
            self._draw()

    def _apply_legend(self, preserve_pos=False):
        if self.ax is None or self._syncing:
            return
        old_leg = self.ax.get_legend()
        if not self.var_legend.get():
            if old_leg is not None:
                old_leg.remove()
            self._draw()
            return
        # ax.legend() senza handles/labels espliciti li ricava con
        # get_legend_handles_labels(), che guarda solo gli artisti REALMENTE
        # presenti sugli assi (ax.lines, ax.patches, ...). Alcuni grafici (es.
        # il biplot della PCA GUI) costruiscono invece la legenda con handle
        # "proxy" — Line2D fittizi con colore+simbolo di gruppo — passati
        # esplicitamente a legend() ma mai aggiunti davvero agli assi:
        # get_legend_handles_labels() non li vede affatto, e ricreare la
        # legenda (riposizionamento, refresh dopo modifica di una linea, ecc.)
        # la svuotava silenziosamente (testo/font che "sparisce" e non torna
        # più). Se l'auto-rilevamento non trova nulla ma una legenda esiste
        # già, riusa il SUO contenuto invece di perderlo. Quando invece gli
        # handle sono reali (caso normale), l'auto-rilevamento resta
        # prioritario: così un'etichetta di linea appena rinominata continua a
        # comparire aggiornata in legenda, come prima di questa modifica.
        handles, labels = self.ax.get_legend_handles_labels()
        if not handles and old_leg is not None:
            handles = list(getattr(old_leg, 'legend_handles', None)
                            or getattr(old_leg, 'legendHandles', []))
            labels = [t.get_text() for t in old_leg.get_texts()]
        # Se richiesto (refresh dopo modifica di una linea), conserva la posizione
        # trascinata invece di ripiombare sul 'loc' del menu.
        anchor = self._legend_anchor() if preserve_pos else None
        # The recreated legend must keep the frame the old one had (otherwise resizing the font added the
        # default frame back).
        old_frame = None
        if old_leg is not None:
            of = old_leg.get_frame()
            old_frame = (old_leg.get_frame_on(), of.get_edgecolor(), of.get_linewidth(),
                         of.get_facecolor(), of.get_alpha())
        if anchor is not None:
            # borderaxespad=0: l'angolo in basso a sinistra atterra ESATTAMENTE
            # sull'ancora misurata. Col padding di default (0.5) ogni ricreazione
            # spostava la legenda di quel margine, facendola "derivare" a ogni
            # modifica di linea (spessore/colore/etichetta).
            leg = self.ax.legend(handles, labels, fontsize=self.var_leg_fs.get(), loc='lower left',
                                  bbox_to_anchor=anchor, bbox_transform=self.ax.transAxes,
                                  borderaxespad=0.0)
        else:
            leg = self.ax.legend(handles, labels, fontsize=self.var_leg_fs.get(), loc=self.var_leg_loc.get())
        if leg is not None:
            if old_frame is not None:
                on, ec, lw, fc, al = old_frame
                leg.set_frame_on(on)
                fr = leg.get_frame()
                fr.set_edgecolor(ec)
                fr.set_linewidth(lw)
                fr.set_facecolor(fc)
                fr.set_alpha(al)
            if self._font_family:
                self._apply_font_to(leg.get_texts())   # la legenda ricreata riprende il font
            leg.set_draggable(True)                     # trascinabile con il mouse
        self._draw()

    def _apply_line_label(self):
        if self._syncing:
            return
        ln = self._selected_line()
        if ln is None:
            return
        new = self.var_line_label.get().strip()
        ln.set_label(new if new else '_nolegend_')
        # aggiorna l'elenco linee e la legenda (se presente)
        idx = int(self.var_line.get().split(':', 1)[0])
        shown = new if new else f"(senza nome {idx})"
        self._line_names[idx] = f"{idx}: {shown}"
        self.cb_line['values'] = self._line_names
        self.cb_line.current(idx)
        if self.ax.get_legend() is not None:
            self._apply_legend(preserve_pos=True)
        self._draw()

    def _apply_line_style(self):
        if self._syncing:
            return
        ln = self._selected_line()
        if ln is None:
            return
        ln.set_linewidth(self.var_line_lw.get())
        ln.set_linestyle(self.var_line_ls.get())
        if self.ax.get_legend() is not None:
            self._apply_legend(preserve_pos=True)
        self._draw()

    def _pick_color(self):
        ln = self._selected_line()
        if ln is None:
            return
        try:
            init = mcolors.to_hex(ln.get_color())
        except (ValueError, TypeError):
            init = '#000000'
        # parent = finestra dell'editor: il dialogo resta ancorato ad essa e alla
        # chiusura non porta in primo piano la finestra principale.
        rgb, hexcol = colorchooser.askcolor(color=init, title="Colore linea", parent=self.root)
        # riporta comunque il focus sull'editor
        self.root.lift()
        self.root.focus_force()
        if hexcol is None:
            return
        ln.set_color(hexcol)
        self.swatch.config(bg=hexcol)
        if self.ax.get_legend() is not None:
            self._apply_legend(preserve_pos=True)
        self._draw()


if __name__ == '__main__':
    root = TkinterDnD.Tk() if HAS_DND else tk.Tk()
    path = sys.argv[1] if len(sys.argv) > 1 else None
    app = PlotEditor(root, path)
    root.mainloop()
