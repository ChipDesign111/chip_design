"""Native layout checks: final raw DRC/ERC must be zero without exclusions."""
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import zipfile


def line(text, key, value):
    pattern=r'(?im)^\s*'+re.escape(key)+r'\s+[^\n]*$'
    text,n=re.subn(pattern,key+' '+value,text)
    if n!=1:
        raise ValueError('Expected one active directive %s; found %d'%(key,n))
    return text


def switch(text, name, on):
    pattern=r'(?m)^\s*(?://\s*)?#DEFINE\s+'+re.escape(name)+r'\b[^\n]*$'
    matches=list(re.finditer(pattern,text))
    if not matches:
        raise ValueError('Missing rule option '+name)
    return re.sub(pattern,('#DEFINE ' if on else '//#DEFINE ')+name,text)


def run(argv,cwd,log,save):
    save(log.with_suffix('.command.json'),{'argv':list(map(str,argv)),'cwd':str(cwd)})
    with log.open('w') as f:
        p=subprocess.run(list(map(str,argv)),cwd=str(cwd),stdout=f,stderr=subprocess.STDOUT,timeout=600 if str(argv[0]) in ['dbAccess','virtuoso'] else 14400)
    text=log.read_text(errors='replace')
    if p.returncode or re.search(r'(?im)^\s*(?:ERROR:|FATAL:|Error [A-Z]+\d+)',text):
        raise ValueError('Native command failed: '+str(log))


def precision(text):
    """Match 2000 DBU/um input, preserving original physical rule resolution."""
    p=re.findall(r'(?im)^\s*PRECISION\s+(\d+)\b',text)
    r=re.findall(r'(?im)^\s*RESOLUTION\s+(\d+)\b',text)
    if len(p)!=1 or len(r)!=1 or int(p[0]) not in [1000,2000]:
        raise ValueError('Unrecognized precision/resolution pair')
    resolution=2000*int(r[0])/int(p[0])
    if resolution!=int(resolution):raise ValueError('Noninteger database resolution')
    return line(line(text,'PRECISION','2000'),'RESOLUTION',str(int(resolution)))


def drc_summary(path):
    text=path.read_text(errors='replace')
    # Native summary totals mandatory. Unknown report syntax never becomes zero.
    checks=re.search(r'TOTAL\s+DRC\s+RuleChecks?\s+Executed\s*[:=]\s*(\d+)',text,re.I)
    results=re.search(r'TOTAL\s+DRC\s+Results\s+Generated\s*[:=]\s*(\d+)(?:\s*\((\d+)\))?',text,re.I)
    rows={};expanded={}
    records=re.findall(r'(?im)^\s*RULECHECK\s+(\S+)\s+\.+\s+TOTAL\s+Result\s+Count\s*=\s*(\d+)\s*\((\d+)\)',text)
    for name,count,flat in records:
        rows[name]=int(count);expanded[name]=int(flat)
    remaining={k:v for k,v in rows.items() if v or expanded[k]}
    parsed=bool(checks and results and rows and int(checks.group(1))==len(records)==len(rows)
                and sum(rows.values())==int(results.group(1))
                and (results.group(2) is None or sum(expanded.values())==int(results.group(2))))
    return {'checks':int(checks.group(1)) if checks else None,
            'raw_results':int(results.group(1)) if results else None,'rule_results':rows,
            'raw_expanded_results':int(results.group(2)) if results and results.group(2) else None,
            'expanded_rule_results':expanded,'remaining_nonzero':remaining,
            'parsed':parsed,'clean':parsed and not remaining and int(results.group(1))==0}


def native_notice_rules(source,mom_free_design=False):
    """Recognize only the two user-approved native reminder implementations."""
    expected={'DRM.R.1':'COPY CHIPx'}
    if mom_free_design:expected['MOM.R.2']='MERGE (CHIP NOT INTERACT MOMDMY_ALL)'
    found=[]
    for name,operation in expected.items():
        match=re.search(r'(?m)^\s*'+re.escape(name)+r'\s*\{([^}]+)\}',source)
        if not match:continue
        body=re.sub(r'//[^\n]*','',match.group(1))
        body=' '.join(x.strip() for x in body.splitlines() if x.strip() and not x.strip().startswith('@'))
        if body==operation:found.append(name)
    return found


def drc_disposition(summary,permitted_notices=()):
    """Keep raw counts intact; every other rule remains a blocking violation."""
    notices={};violations=dict(summary['remaining_nonzero'])
    for name in permitted_notices:
        if name not in ('DRM.R.1','MOM.R.2'):raise ValueError('Unsupported reminder rule: '+name)
        if summary['rule_results'].get(name)==1 and summary['expanded_rule_results'].get(name)==1:
            notices[name]=violations.pop(name)
    return {'native_reminders':notices,'blocking_violations':violations,
            'passed':bool(summary['parsed'] and not violations),
            'raw_counts_unchanged':True}


def execute(root,physical,config,report,save,sha):
    work=root/'layout_signoff';evidence=work/'evidence';soc=root/'soc-stu';layout=soc/'layout'
    if not layout.is_dir():
        raise ValueError('Missing frozen soc-stu/layout')
    workspace=layout/'workspace'
    pdk=Path(config['pdk_root']);process=pdk/config['process_pdk']
    py=root.parent.parent/'tools/layout_signoff_python/bin/python'
    if not py.is_file():
        py.parent.parent.parent.mkdir(parents=True,exist_ok=True)
        run(['python3.12','-m','venv',py.parent.parent],workspace,evidence/'create_python.log',save)
        run([py,'-m','pip','install','--no-cache-dir','--disable-pip-version-check','gdstk==0.9.61','numpy==2.2.6'],workspace,evidence/'python_dependencies.log',save)
    run([py,'-c','import gdstk,numpy; assert gdstk.__version__=="0.9.61"; assert numpy.__version__=="2.2.6"; print(gdstk.__version__,numpy.__version__)'],workspace,evidence/'python_versions.log',save)
    # New private OA library mapping; inherited user libraries/runsets not loaded.
    private_tech=workspace/'tsmc18_project'
    (workspace/'cds.lib').write_text('DEFINE basic /opt/eda/Cadence/IC618/tools/dfII/etc/cdslib/basic\nDEFINE analogLib /opt/eda/Cadence/IC618/tools/dfII/etc/cdslib/artist/analogLib\nDEFINE tsmc18 '+str(process/'tsmc18')+'\nDEFINE tsmc18_project '+str(private_tech)+'\nDEFINE to_iohelpers '+str(pdk/'io/T18_1P6M_CUP_IO')+'\n')
    (workspace/'.cdsinit').write_text('load("/opt/eda/Mentor/aok_cal_2022.3_17.8/lib/calibre.OA.skl")\n')
    tech_source=workspace/'techfile'
    tech,n=re.subn(r'(\(\s*maskLayout\s+"micron"\s+)1000\b',r'\g<1>2000',tech_source.read_text())
    if n!=1:raise ValueError('Unrecognized original technology units')
    tech_path=workspace/'technology_2000.tf';tech_path.write_text(tech)
    skill=workspace/'prepare_technology.il'
    skill.write_text('''unless(ddCreateLib("tsmc18_project" "%s") error("Cannot create private tech library"))
tf=techOpenTechFile("tsmc18_project" "tech.db" "w")
unless(tf error("Cannot open private technology"))
unless(tcLoadTechFile(tf "%s" "w") error("Cannot compile private technology"))
unless(techGetDBUPerUU(tf "maskLayout")==2000 error("Private DBU readback mismatch"))
unless(techSaveTechFile(tf) error("Cannot save private technology"))
printf("LAYOUT_SIGNOFF_PRIVATE_TECH_DBU=2000\\n")
exit(0)
'''%(private_tech,tech_path))
    run(['dbAccess','-load',skill],workspace,evidence/'private_tech.log',save)
    if 'LAYOUT_SIGNOFF_PRIVATE_TECH_DBU=2000' not in (evidence/'private_tech.log').read_text():
        raise ValueError('Private technology preparation did not finish')
    pre=workspace/'my_soc_top_preDummy.gds'
    ring_zip=pdk/'tsmc180/Foundry Design Documents/t018lodr001_2_15.zip'
    command=[py,root/'deploy/server/layout_signoff/geometry.py',work/'inputs/my_soc_top.gds.gz',pre,ring_zip,evidence/'geometry.json',
             '--outer-side-um',str(config['seal_ring_outer_side_um']),
             '--inner-gap-um',str(config['seal_ring_inner_gap_um'])]
    if config.get('measured_pvdd2_pimp_patch'):command.append('--patch-io')
    run(command,workspace,evidence/'geometry.log',save)
    run(['strmin','-library','my_soc_top_manual','-strmFile',pre,'-topCell','my_soc_top',
         '-attachTechFileOfLib','tsmc18_project','-layerMap',process/'tsmc18/tsmc18.layermap',
         '-dbuPerUU','2000','-reportPrecisionLoss','-logFile',evidence/'strmin_pre.log'],workspace,evidence/'strmin_pre_stdout.log',save)
    report['stages']['oa_sealring_poc']={'status':'generated_and_imported','pre_gds_sha256':sha(pre)}
    save(evidence/'progress.json',report)
    rules=layout/'rule';rundirs={}
    def drc(kind,source,gds,top,final=False):
        directory=workspace/kind;directory.mkdir();rundirs[kind]=directory
        text=precision(source.read_text(errors='replace'))
        for key,value in [('LAYOUT PATH','"'+str(gds)+'"'),('LAYOUT PRIMARY','"'+top+'"'),
                          ('DRC RESULTS DATABASE','"'+str(directory/'results.db')+'" ASCII'),
                          ('DRC SUMMARY REPORT','"'+str(directory/'summary.rpt')+'"')]:
            text=line(text,key,value)
        deck=rules/(kind+'.drc');deck.write_text(text)
        save(evidence/(kind+'_inputs.json'),{'gds_sha256':sha(gds),'top':top,'source_rule_sha256':sha(source),'configured_rule_sha256':sha(deck)})
        report['stages'][kind]={'status':'running'}
        save(evidence/'progress.json',report)
        run(['calibre','-hyper','-turbo','8','-hier','-drc',deck],directory,evidence/(kind+'.log'),save)
        summary=drc_summary(directory/'summary.rpt');shutil.copyfile(str(directory/'summary.rpt'),str(evidence/(kind+'.summary')))
        report['stages'][kind]={'status':'executed_review_required','summary':summary}
        save(evidence/'progress.json',report)
        return summary
    before=drc('drc_preDummy',rules/'calibre.drc',pre,'my_soc_top')
    # Do not guess private IO implant patches: inspect actual rule markers first.
    if before['rule_results'].get('CO.R.4',0):
        raise ValueError('Actual preDummy CO.R.4 requires measured private IO geometry correction')
    dummy=layout/'dummy/manual_final';dummy.mkdir(parents=True,exist_ok=True)
    for stage,src,stem in [('dummy_metal',config['dummy_metal'],'DM'),('dummy_od_po',config['dummy_od_po'],'DOD')]:
        source=Path(src);text=precision(source.read_text(errors='replace'))
        text=line(text,'LAYOUT PATH','"'+str(pre)+'"');text=line(text,'LAYOUT PRIMARY','"my_soc_top"')
        if stage=='dummy_metal':
            for n in ['THICK_40K_M6','THICK_M6','THICK_30K_M6']:
                text=switch(text,n,False)
            for name in ['dmW_M6','dmL_M6']:
                text,n=re.subn(r'(?m)^(VARIABLE\s+'+name+r'\s+)0\.6\b',r'\g<1>0.8',text)
                if n!=1:raise ValueError('Ambiguous ordinary M6 dummy branch')
            ordinary=re.search(r'(?m)^VARIABLE\s+dmW_M6\s+0\.8\b',text)
            if not ordinary:raise ValueError('Ordinary M6 branch not identified')
            prefix=text[:ordinary.start()];suffix=text[ordinary.start():]
            suffix,n=re.subn(r'(?m)^(VARIABLE\s+minD_M6\s+)0\.3\b',r'\g<1>'+str(config['ordinary_m6_dummy_density_target']),suffix,count=1)
            if n!=1:raise ValueError('Missing ordinary M6 density target')
            suffix,n=re.subn(r'(?m)^(VARIABLE\s+WdmS_M6\s+)2\.0\b',r'\g<1>'+str(config['ordinary_m6_large_dummy_spacing_um']),suffix,count=1)
            if n!=1:raise ValueError('Missing ordinary M6 large pattern spacing')
            text=prefix+suffix
        deck=dummy/source.name;deck.write_text(text)
        save(evidence/(stage+'_inputs.json'),{'gds_sha256':sha(pre),'original_rule_sha256':sha(source),'configured_rule_sha256':sha(deck)})
        run(['calibre','-hyper','-turbo','8','-hier','-drc',deck],dummy,evidence/(stage+'.log'),save)
        if not (dummy/(stem+'.gds')).is_file() or not (dummy/(stem+'.gds')).stat().st_size:
            raise ValueError('Dummy generation did not produce '+stem+'.gds')
        shutil.copyfile(str(dummy/(stem+'.sum')),str(evidence/(stem+'.sum')))
        report['stages'][stage]={'status':'generated','output_sha256':sha(dummy/(stem+'.gds'))}
    final=workspace/'my_soc_top_postDummy.gds'
    run(['calibredrv','-a','layout','filemerge','-in',pre,'-in',dummy/'DOD.gds','-in',dummy/'DM.gds',
         '-rename','-createtop','my_soc_top_postDummy','-out',final],dummy,evidence/'merge.log',save)
    identity=sha(final);report['stages']['merge']={'status':'generated','final_gds_sha256':identity}
    run(['strmin','-library','my_soc_top_final','-strmFile',final,'-topCell','my_soc_top_postDummy',
         '-attachTechFileOfLib','tsmc18_project','-layerMap',process/'tsmc18/tsmc18.layermap','-dbuPerUU','2000',
         '-reportPrecisionLoss','-logFile',evidence/'strmin_final.log'],workspace,evidence/'strmin_final_stdout.log',save)
    after=drc('drc_postDummy',rules/'calibre.drc',final,'my_soc_top_postDummy',True)
    permitted=native_notice_rules((rules/'calibre.drc').read_text(errors='replace'),
                                  config.get('design_contains_mom_capacitors') is False)
    disposition=drc_disposition(after,permitted)
    report['stages']['drc_postDummy']['disposition']=disposition
    lvsdir=workspace/'lvs_postDummy';lvsdir.mkdir()
    text=precision((rules/'calibre.lvs').read_text(errors='replace'))
    for key,value in [('LAYOUT PATH','"'+str(final)+'"'),('LAYOUT PRIMARY','"my_soc_top_postDummy"'),
                      ('SOURCE PATH','"'+str(work/'my_soc_top.cdl')+'"'),('SOURCE PRIMARY','"my_soc_top"'),
                      ('TEXT DEPTH','1'),('PORT DEPTH','1'),('VIRTUAL CONNECT COLON','NO'),
                      ('LVS REDUCE SPLIT GATES','YES'),('LVS REPORT','"'+str(lvsdir/'lvs.report')+'"'),
                      ('ERC RESULTS DATABASE','"'+str(lvsdir/'erc.results')+'" ASCII'),
                      ('ERC SUMMARY REPORT','"'+str(lvsdir/'erc.summary')+'"')]:
        # LVS REPORT option/maximum are separate directives.
        if key=='LVS REPORT':
            text,n=re.subn(r'(?im)^LVS REPORT\s+"[^\n]+$',key+' '+value,text)
            if n!=1:raise ValueError('Ambiguous LVS report path')
        else:text=line(text,key,value)
    text+='\nLVS EXECUTE ERC YES\n'
    # Preserve every native comparison/tolerance statement; never loosen PR.
    native_properties=re.findall(r'(?im)^\s*TRACE PROPERTY\b[^\n]*',(rules/'calibre.lvs').read_text(errors='replace'))
    if not native_properties:raise ValueError('Native LVS property comparisons missing')
    if re.findall(r'(?im)^\s*TRACE PROPERTY\b[^\n]*',text)!=native_properties:
        raise ValueError('Native LVS property comparisons changed')
    text=line(text,'LVS REPORT MAXIMUM','ALL')
    deck=rules/'my_soc_top_postDummy.lvs';deck.write_text(text)
    save(evidence/'lvs_inputs.json',{'gds_sha256':identity,'cdl_sha256':sha(work/'my_soc_top.cdl'),'configured_deck_sha256':sha(deck),'native_property_comparisons_preserved':True,'native_property_statements':native_properties})
    run(['calibre','-lvs','-hier','-turbo','8',deck],lvsdir,evidence/'lvs.log',save)
    lvs=(lvsdir/'lvs.report').read_text(errors='replace');shutil.copyfile(str(lvsdir/'lvs.report'),str(evidence/'lvs.report'))
    if (lvsdir/'erc.summary').exists():shutil.copyfile(str(lvsdir/'erc.summary'),str(evidence/'erc.summary'))
    if (lvsdir/'erc.results').exists():shutil.copyfile(str(lvsdir/'erc.results'),str(evidence/'erc.results'))
    overall=lvs.split('OVERALL COMPARISON RESULTS',1)[-1][:500]
    correct=bool(re.search(r'\bCORRECT\b',overall))
    report['stages']['lvs_erc']={'status':'executed_review_required','lvs_correct':correct,
        'trace_property_count':len(re.findall(r'(?im)^\s*TRACE PROPERTY\s',lvs)),'erc':'all residual objects require review; no blanket waiver'}
    ant=drc('antenna',rules/'ant.drc',final,'my_soc_top_postDummy')
    with zipfile.ZipFile(pdk/'tsmc180/Foundry Design Documents/t000cldr002c1_1_9_1a.zip') as z:
        with tarfile.open(fileobj=io.BytesIO(z.read('DRC_Calibre_AL_WB_FC_v19_1a1.tar.gz')),mode='r:gz') as t:
            wb=t.extractfile('wire_bond/0.18um/C18_WIRE_BOND_6M.19_1a1').read().decode()
    for name,on in [('PITCH_55_SINGLE',True),('PITCH_60_STAGGER',False),('OBV_CUP',True)]:wb=switch(wb,name,on)
    wbfile=rules/'wb_reference.drc';wbfile.write_text(wb)
    bond=drc('wire_bond',wbfile,final,'my_soc_top_postDummy')
    if bond['raw_results']:
        drc('wire_bond_original_diagnostic',wbfile,work/'inputs/my_soc_top.gds.gz','my_soc_top')
    if sha(final)!=identity:raise ValueError('Final GDS changed between independent checks')
    save(evidence/'final_inputs.json',{'gds_sha256':identity,'cdl_sha256':sha(work/'my_soc_top.cdl'),'unchanged':True})
    # Actual report parsing and ERC object review required; never infer clean.
    report['flow_completed']=True
    run([py,root/'deploy/server/layout_signoff/review_erc.py',lvsdir/'erc.summary',lvsdir/'erc.results',final,evidence/'erc_review.json'],workspace,evidence/'erc_review.log',save)
    erc=json.loads((evidence/'erc_review.json').read_text())
    report['stages']['lvs_erc']['erc_review']=erc
    errors=[]
    if not disposition['passed']:errors.append('Final DRC has real violations or incomplete reports; native reminders are separate')
    if not correct:errors.append('LVS not CORRECT')
    if not ant['clean']:errors.append('Final antenna not clean or report incomplete')
    if not bond['clean']:errors.append('Wire Bond not clean or report incomplete')
    if not erc['erc_clean'] or erc['errors']:errors.append('Final raw ERC is nonzero or incomplete; native PAD/substrate exceptions forbidden')
    report['blockers']+=errors
    report['acceptance_policy']='zero_real_violations_native_reminders_20261210'
    report['native_reminders']=disposition['native_reminders']
    report['stages']['drc_postDummy']['status']='passed' if disposition['passed'] else 'failed'
    report['stages']['lvs_erc']['status']='passed' if correct and erc['erc_clean'] and not erc['errors'] else 'failed'
    for name,summary in [('antenna',ant),('wire_bond',bond)]:
        report['stages'][name]['status']='passed' if summary['clean'] else 'failed'
    report['layout_signoff_pass']=not errors
    report['status']='failed_checks' if errors else 'zero_real_violation_checks_passed'
    return 1 if errors else 0
