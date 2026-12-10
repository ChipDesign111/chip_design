"""Recheck a frozen final GDS with zero real violations and native tolerances.

Writes only to a new directory. The reference GDS/CDL and shared rules stay
read-only; this diagnostic does not regenerate dummy or claim a repaired layout.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import time

from backend import drc_disposition, drc_summary, line, native_notice_rules, precision, run
from review_erc import review


def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''):h.update(block)
    return h.hexdigest()


def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')


def execute(reference,output,expected,mom_free_design=False):
    reference=reference.resolve();output=output.resolve()
    if output.is_relative_to(reference) or reference.is_relative_to(output):
        raise ValueError('Use a separate diagnostic directory, outside the frozen reference')
    output.mkdir(parents=True,exist_ok=False)
    gds=reference/'soc-stu/layout/workspace/my_soc_top_postDummy.gds'
    cdl=reference/'layout_signoff/my_soc_top.cdl'
    rules=reference/'soc-stu/layout/rule'
    inputs={str(p):sha(p) for p in [gds,cdl,rules/'calibre.drc',rules/'calibre.lvs']}
    result={'acceptance_policy':'zero_real_violations_native_reminders_20261210','status':'running',
            'design_declared_mom_free':mom_free_design,
            'started_unix':time.time(),'input_sha256':inputs,'checks':{},'blockers':[]}
    try:
        if inputs[str(gds)]!=expected:raise ValueError('Frozen final GDS SHA mismatch')
        save(output/'result.json',result)
        d=output/'drc';d.mkdir()
        text=precision((rules/'calibre.drc').read_text(errors='replace'))
        for key,value in [('LAYOUT PATH','"'+str(gds)+'"'),('LAYOUT PRIMARY','"my_soc_top_postDummy"'),
                          ('DRC RESULTS DATABASE','"'+str(d/'results.db')+'" ASCII'),
                          ('DRC SUMMARY REPORT','"'+str(d/'summary.rpt')+'"')]:text=line(text,key,value)
        deck=d/'native.drc';deck.write_text(text)
        run(['calibre','-hyper','-turbo','8','-hier','-drc',deck],d,d/'tool.log',save)
        result['checks']['drc']=drc_summary(d/'summary.rpt')
        permitted=native_notice_rules((rules/'calibre.drc').read_text(errors='replace'),mom_free_design)
        result['checks']['drc_disposition']=drc_disposition(result['checks']['drc'],permitted)
        if not result['checks']['drc_disposition']['passed']:result['blockers'].append('Final DRC has real violations/incomplete reports')
        save(output/'result.json',result)
        d=output/'lvs';d.mkdir()
        source=(rules/'calibre.lvs').read_text(errors='replace')
        text=precision(source)
        for key,value in [('LAYOUT PATH','"'+str(gds)+'"'),('LAYOUT PRIMARY','"my_soc_top_postDummy"'),
                          ('SOURCE PATH','"'+str(cdl)+'"'),('SOURCE PRIMARY','"my_soc_top"'),
                          ('TEXT DEPTH','1'),('PORT DEPTH','1'),('VIRTUAL CONNECT COLON','NO'),
                          ('LVS REDUCE SPLIT GATES','YES'),
                          ('ERC RESULTS DATABASE','"'+str(d/'erc.results')+'" ASCII'),
                          ('ERC SUMMARY REPORT','"'+str(d/'erc.summary')+'"')]:text=line(text,key,value)
        text,n=re.subn(r'(?im)^LVS REPORT\s+"[^\n]+$','LVS REPORT "'+str(d/'lvs.report')+'"',text)
        if n!=1:raise ValueError('Ambiguous LVS report path')
        text=line(text,'LVS REPORT MAXIMUM','ALL')
        text+='\nLVS EXECUTE ERC YES\n'
        properties=re.findall(r'(?im)^\s*TRACE PROPERTY\b[^\n]*',source)
        if not properties or re.findall(r'(?im)^\s*TRACE PROPERTY\b[^\n]*',text)!=properties:
            raise ValueError('Native property comparisons changed or missing')
        deck=d/'native.lvs';deck.write_text(text)
        save(d/'inputs.json',{'native_property_statements':properties,
             'native_property_comparisons_preserved':True,'configured_deck_sha256':sha(deck)})
        run(['calibre','-lvs','-hier','-turbo','8',deck],d,d/'tool.log',save)
        report=(d/'lvs.report').read_text(errors='replace')
        correct=bool(re.search(r'\bCORRECT\b',report.split('OVERALL COMPARISON RESULTS',1)[-1][:500]))
        result['checks']['lvs']={'correct':correct,'native_property_comparisons_preserved':True}
        if not correct:result['blockers'].append('LVS is not CORRECT at native tolerances')
        erc=review(d/'erc.summary',d/'erc.results',gds);save(d/'erc_review.json',erc)
        result['checks']['erc']=erc
        if not erc['erc_clean'] or erc['errors']:result['blockers'].append('Raw final ERC is not zero/complete')
        result['status']='failed_checks' if result['blockers'] else 'zero_real_violation_baseline_passed'
        return 1 if result['blockers'] else 0
    except Exception as error:
        result['status']='failed';result['blockers'].append(str(error));return 2
    finally:
        changed=[name for name,digest in inputs.items() if sha(Path(name))!=digest]
        result['original_inputs_unchanged']=not changed
        if changed:result['status']='failed';result['blockers'].append('Original inputs changed: '+str(changed))
        result['finished_unix']=time.time();save(output/'result.json',result)
        if changed:raise RuntimeError('Original physical input changed; baseline invalid')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--reference',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--expected-gds-sha256',required=True)
    p.add_argument('--mom-free-design',action='store_true',help='Declare the audited design contains no MOM capacitor')
    a=p.parse_args();raise SystemExit(execute(a.reference,a.output,a.expected_gds_sha256,a.mom_free_design))
