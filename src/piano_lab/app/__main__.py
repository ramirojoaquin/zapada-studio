# Los procesos hijos (multiprocessing "spawn": el pool de work_loader y el piano en vivo) reimportan este archivo como
# __mp_main__: sin la guarda cada uno abriría otra ventana, y con la importación adentro no cargan toda la interfaz
# (unos 120 MB por proceso) para nada.
if __name__ == "__main__":
    from piano_lab.app.main_window import run

    raise SystemExit(run())
