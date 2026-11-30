"""PyInstaller entry; also runnable from a source checkout."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent / 'src'))
from safeflow.ui.main_window import main

if __name__ == '__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    if len(sys.argv) == 3 and sys.argv[1] == '--profile-live':
        sys.path.insert(0,str(Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parent))/'scripts'))
        from profile_desktop import main_live
        raise SystemExit(main_live(sys.argv[2]))
    if len(sys.argv) == 3 and sys.argv[1] == '--profile-playback':
        sys.path.insert(0,str(Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parent))/'scripts'))
        from profile_desktop import main as profile_desktop
        raise SystemExit(profile_desktop(sys.argv[2]))
    if len(sys.argv) == 3 and sys.argv[1] == '--check-matrix':
        sys.path.insert(0,str(Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parent))/'scripts'))
        from check_strategy_matrix import main as check_matrix
        raise SystemExit(check_matrix(sys.argv[2]))
    if len(sys.argv) == 3 and sys.argv[1] == '--check-scenes':
        sys.path.insert(0,str(Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parent))/'scripts'))
        from check_scene_switches import main as check_scenes
        raise SystemExit(check_scenes(sys.argv[2]))
    if len(sys.argv) == 3 and sys.argv[1] == '--showcase':
        from safeflow.ui.continuous_showcase import main as showcase
        raise SystemExit(showcase(sys.argv[2]))
    if len(sys.argv) == 3 and sys.argv[1] == '--continuous-smoke':
        from safeflow.ui.continuous_smoke import main as continuous_smoke
        raise SystemExit(continuous_smoke(sys.argv[2]))
    if len(sys.argv) == 3 and sys.argv[1] == '--smoke-test':
        from safeflow.ui.smoke import main as smoke_main
        raise SystemExit(smoke_main(sys.argv[2]))
    if '--legacy' in sys.argv:
        raise SystemExit(main())
    from safeflow.ui.continuous_window import main as continuous_main
    raise SystemExit(continuous_main())
