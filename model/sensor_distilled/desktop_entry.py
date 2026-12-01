"""Double-click entry: USB phone + genuine SoC RTL; no reference fallback."""
import json
from pathlib import Path
import sys
import traceback


def self_test(path):
    import time
    import numpy as np
    from app_paths import HERE
    from rtl_runtime import RtlProcess
    start=time.perf_counter();process=None
    try:
        fixture=np.load(HERE/'desktop_selftest.npz');process=RtlProcess();frames=[]
        for raw in fixture['raw']:
            result=process.step(raw)
            if result['new_prediction']:frames.append(result)
        assert len(frames)==3
        for i,result in enumerate(frames):
            for key in ('features','hidden','scores'):
                assert result[key]==fixture[key][i].tolist(),(key,i)
        report=dict(passed=True,backend='soc-rtl',samples=160,inferences=3,
                    source='public HAPT fixture, no phone access',
                    all_features_hidden_scores_match=True,seconds=time.perf_counter()-start,
                    final_counters={k:frames[-1][k] for k in ('npu_starts','dma_descriptors','dma_bytes','stack_used')})
    except Exception:
        report=dict(passed=False,error=traceback.format_exc())
    finally:
        if process is not None:process.close()
    Path(path).write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    return 0 if report['passed'] else 1


if __name__=='__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    if '--self-test' in sys.argv:
        raise SystemExit(self_test(sys.argv[sys.argv.index('--self-test')+1]))
    try:
        if '--windows' in sys.argv:sys.argv.remove('--windows')
        elif '--phone' not in sys.argv:sys.argv.append('--phone')
        from live_pc import main
        main()
    except Exception:
        from app_paths import state_dir
        directory=state_dir();directory.mkdir(parents=True,exist_ok=True)
        (directory/'startup_error.log').write_text(traceback.format_exc(),encoding='utf-8')
        import tkinter as tk
        from tkinter import messagebox
        root=tk.Tk();root.withdraw()
        messagebox.showerror('启动失败','请查看启动日志：\n'+str(directory/'startup_error.log'))
        root.destroy()
