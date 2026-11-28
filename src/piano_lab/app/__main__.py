from piano_lab.app.main_window import run

# Los procesos del pool (multiprocessing "spawn") reimportan este archivo como __mp_main__: sin la guarda
# cada trabajador abriría otra ventana en vez de quedar esperando tareas.
if __name__ == "__main__":
    raise SystemExit(run())
