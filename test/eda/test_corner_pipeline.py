"""Host-only orchestration contracts: no EDA tools or SSH are invoked."""
import importlib.util,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('corner_pipeline',ROOT/'eda/pipeline.py')
pipeline=importlib.util.module_from_spec(spec);spec.loader.exec_module(pipeline)

class Corners(unittest.TestCase):
    def exercise(self,all_corners=True,initial_clean=True,strict=True,negative_clean=True):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);dist=root/'eda/dist';dist.mkdir(parents=True)
            cfg=root/'eda/server/config';cfg.mkdir(parents=True)
            (cfg/'design.json').write_text(json.dumps({'analysis_profile':'matched_TT_SS_FF0_FFm40_SI_off_native_low_RC'}))
            calls=[];modes=[]
            def command(script,*args,capture=False):
                calls.append((script,args))
                if script=='eda/remote.py':
                    (dist/'last_upload.json').write_text(json.dumps({'upload':'/uploads/physical'}))
                elif script=='eda/postsim.py':
                    if args[0]=='run':
                        modes.append(args[args.index('--sdf-mode')+1])
                        (dist/'last_postsim.json').write_text(json.dumps({'upload':'/uploads/simulation'}))
                    elif args[0]=='status':return json.dumps({'complete':True})
                    elif args[0]=='fetch':
                        out=Path(args[args.index('--output')+1]);out.mkdir()
                        (out/'audit.json').write_text(json.dumps({'normal_postsim_pass':True,'all_phase_dynamic_timing_clean':initial_clean,'negative_path_delay_support_complete':negative_clean}))
            argv=['pipeline.py','run','--start-at','implementation','--output',str(root/'result')]
            if all_corners:argv.append('--all-corners')
            if strict:argv.append('--strict-reset-timing')
            with patch.object(pipeline,'ROOT',root),patch.object(pipeline,'command',side_effect=command),patch.object(sys,'argv',argv):
                if strict and not initial_clean:
                    with self.assertRaisesRegex(RuntimeError,'Initial/active/final'):pipeline.main()
                elif all_corners and not negative_clean:
                    with self.assertRaisesRegex(RuntimeError,'negative path'):pipeline.main()
                else:pipeline.main()
            journal=json.loads((root/'result/pipeline.json').read_text())
            return modes,calls,journal

    def test_all_four_corners_then_signoff(self):
        modes,calls,journal=self.exercise()
        self.assertEqual(modes,['tt','pvt-max','pvt-min','ff0-min'])
        self.assertEqual(calls[-1][0],'eda/signoff.py')
        self.assertEqual(journal['status'],'completed')
        self.assertEqual(sum(c[0]=='eda/postsim.py' and c[1][0]=='timing' for c in calls),1)

    def test_initial_reset_failure_stops_before_other_corners_and_signoff(self):
        modes,calls,journal=self.exercise(initial_clean=False)
        self.assertEqual(modes,['tt'])
        self.assertFalse(any(c[0]=='eda/signoff.py' for c in calls))
        self.assertEqual(journal['status'],'failed_or_review_required')

    def test_negative_delay_clamp_stops_before_signoff(self):
        modes,calls,journal=self.exercise(negative_clean=False)
        self.assertEqual(modes,['tt'])
        self.assertFalse(any(c[0]=='eda/signoff.py' for c in calls))
        self.assertEqual(journal['status'],'failed_or_review_required')

    def test_legacy_tt_flow_remains_available(self):
        modes,calls,journal=self.exercise(all_corners=False,strict=False,initial_clean=False)
        self.assertEqual(modes,['tt'])
        self.assertEqual(journal['status'],'completed')

if __name__=='__main__':unittest.main(verbosity=2)
