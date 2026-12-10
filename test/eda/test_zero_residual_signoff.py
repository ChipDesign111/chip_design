"""The former DRC/IO exemptions must fail the raw-zero acceptance gate."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'eda/server/tools'))

def load(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    return mod

backend=load('strict_layout_backend','eda/server/layout_signoff/backend.py')
checks=load('strict_physical_checks','eda/server/tools/checks.py')

class ZeroResidual(unittest.TestCase):
    def parse(self,rows,total,expanded=None,checks_count=None):
        text=''.join('RULECHECK %s .... TOTAL Result Count = %d (%d)\n'%r for r in rows)
        text+='TOTAL DRC RuleChecks Executed: %d\n'%(len(rows) if checks_count is None else checks_count)
        text+='TOTAL DRC Results Generated: %d (%d)\n'%(total,total if expanded is None else expanded)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'summary';p.write_text(text)
            return backend.drc_summary(p)

    def test_clean_complete_report(self):
        self.assertTrue(self.parse([('M1.S',0,0)],0)['clean'])

    def test_former_excluded_families_block(self):
        for rule in ['DRM.R.1','ESD.25g','MOM.R.2','LUP.3.3g_3.3V']:
            with self.subTest(rule=rule):
                r=self.parse([(rule,1,6)],1,6)
                self.assertTrue(r['parsed']);self.assertFalse(r['clean'])
                self.assertIn(rule,r['remaining_nonzero'])

    def test_missing_rule_blocks_even_zero_total(self):
        self.assertFalse(self.parse([('M1.S',0,0)],0,checks_count=2)['clean'])

    def test_duplicate_rule_blocks(self):
        self.assertFalse(self.parse([('M1.S',0,0),('M1.S',0,0)],0)['clean'])

    def test_expanded_total_mismatch_blocks(self):
        self.assertFalse(self.parse([('M1.S',0,0)],0,1)['clean'])

    def test_expanded_only_violation_blocks(self):
        self.assertFalse(self.parse([('M1.S',0,1)],0,1)['clean'])

    def test_io_abstract_report_is_not_clean(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'connect.rpt'
            p.write_text('Net VDDPST: no routing\nNet VSSPST: no routing\n2 Problem(s) (IMPVFC-98):\n2 total info(s) created.\n')
            with self.assertRaises(ValueError):checks.signal_connectivity(Path(d),p)

    def test_previously_expected_pad_overlap_blocks(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'place.rpt'
            p.write_text('Number of Unplaced Instances = 0\nset pchkIoOverlapList [list {i_pad_N_vdd_1}]\n')
            with self.assertRaises(ValueError):checks.placement(p)

    def test_reminders_do_not_change_raw_counts(self):
        r=self.parse([('DRM.R.1',1,1),('MOM.R.2',1,1)],2)
        d=backend.drc_disposition(r,['DRM.R.1','MOM.R.2'])
        self.assertTrue(d['passed']);self.assertEqual(r['raw_results'],2)
        self.assertFalse(r['clean']);self.assertEqual(len(d['native_reminders']),2)

    def test_reminders_cannot_hide_real_esd_violation(self):
        r=self.parse([('DRM.R.1',1,1),('ESD.25g',1,6)],2,7)
        d=backend.drc_disposition(r,['DRM.R.1'])
        self.assertFalse(d['passed']);self.assertIn('ESD.25g',d['blocking_violations'])

    def test_reminder_implementation_must_match(self):
        source='DRM.R.1 { @ reminder\n COPY CHIPx\n}\nMOM.R.2 { @ no MOM\n MERGE (CHIP NOT INTERACT MOMDMY_ALL)\n}'
        self.assertEqual(backend.native_notice_rules(source),['DRM.R.1'])
        self.assertEqual(backend.native_notice_rules(source,True),['DRM.R.1','MOM.R.2'])
        self.assertEqual(backend.native_notice_rules(source.replace('COPY CHIPx','COPY OTHER')),[])

    def test_extra_reminder_markers_block(self):
        r=self.parse([('DRM.R.1',2,2)],2)
        self.assertFalse(backend.drc_disposition(r,['DRM.R.1'])['passed'])

if __name__=='__main__':unittest.main()
