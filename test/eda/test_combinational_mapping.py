"""All-corner mapping must remove FF-only negatives without changing libraries."""
import importlib.util,json,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('mapping',ROOT/'eda/server/tools/combinational_mapping.py')
mapping=importlib.util.module_from_spec(spec);spec.loader.exec_module(mapping)

def lib(negative):
    return '\n'.join('cell (%s) { pin(Z) { timing() { cell_rise(t) { values("%s"); } } } }'%(name,value) for name,value in [('BASE',-0.1),('FF_ONLY',negative),('SAFE',0.1)])+'\ncell (SEQ) { ff(IQ,IQN) { next_state:D; } pin(Q) { timing() { cell_rise(t) { values("-0.2"); } } } }'

class Mapping(unittest.TestCase):
    def test_four_corner_union_and_native_files_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);libs=root/'pdk/tcb018gbwp7t_290a/TSMCHOME/digital/Front_End/timing_power_noise/NLDM/tcb018gbwp7t_270a';libs.mkdir(parents=True)
            snapshots={}
            for suffix,value in [('tc',0.1),('wc',0.1),('bc',-0.03),('lt',-0.04)]:
                p=libs/('tcb018gbwp7t'+suffix+'.lib');p.write_text(lib(value));snapshots[p]=p.read_bytes()
            work=root/'work';(work/'flow/config').mkdir(parents=True);(work/'evidence').mkdir()
            report=mapping.prepare_mapping(work,{'pdk_root':str(root/'pdk'),'combinational_cell_mapping':'pvt_nonnegative_tables'})
            self.assertEqual(set(report['excluded_native_masters']),{'BASE','FF_ONLY'})
            self.assertEqual(set(report['excluded_native_masters']['FF_ONLY']),{'FF0','FFm40'})
            self.assertEqual(len(report['native_corner_libraries']),4)
            self.assertFalse(report['timing_values_modified'])
            for p,original in snapshots.items():self.assertEqual(p.read_bytes(),original)
            tt=mapping.prepare_mapping(work,{'pdk_root':str(root/'pdk'),'combinational_cell_mapping':'tt_nonnegative_tables'})
            self.assertEqual(set(tt['excluded_native_masters']),{'BASE'})

if __name__=='__main__':unittest.main(verbosity=2)
