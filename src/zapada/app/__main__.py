# Child processes (multiprocessing "spawn": the work_loader pool and the live piano) re-import this file as __mp_main__:
# without the guard each one would open another window, and with the import inside it they do not load the whole
# interface (about 120 MB per process) for nothing.
if __name__ == "__main__":
    from zapada.app.main_window import run

    raise SystemExit(run())
