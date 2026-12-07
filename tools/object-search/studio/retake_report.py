"""Retake the missing angles from a local Patch Atlas photo report."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from check_progress import capture_index, csv_cell, object_report, FIELDS, profile_dir
from make_capture_list import crashed_spawns, full_model_path, nested_model_paths
from run_batch import close_game, install_mission, start_studio, DEFAULT_STUDIO

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CAT = HERE.parent / 'catalogue.json'
LOG = HERE / 'studio_captures.jsonl'
COLS = ('Category','Subcategory','Object','Original image path','Side','Status','Attempts','Reason','Target','Photo path','Updated UTC')
MISSING = {'Side 1': (0,), 'Side 2': (1,), 'Side 1 and Side 2': (0, 1), 'One decal image': (0,)}
MAX_ATTEMPTS = 2


def utc():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def excel(mode, book, source, queue=None, failure=None, generated=False):
    cmd = ['powershell.exe','-NoLogo','-NoProfile','-File',str(HERE/'retake_excel.ps1'),
           '-Mode',mode,'-Book',str(book),'-SourceCsv',str(source)]
    if queue:
        cmd.extend(['-QueueCsv',str(queue),'-FailuresCsv',str(failure)])
    if generated:
        cmd.append('-GeneratedBook')
    subprocess.run(cmd, check=True)


def choose_report(name):
    if name:
        p = Path(name.strip().strip('"')).expanduser().resolve()
        if p.is_file() and p.suffix.lower() in ('.csv','.xlsx'):
            return p
        raise ValueError('Choose an existing .csv or .xlsx photo status report.')
    folders = [Path.home(), Path.home()/'Documents', ROOT, HERE]
    for folder in folders:
        for ext in ('.xlsx','.csv'):
            p = folder / ('Patch-Atlas-Photo-Status' + ext)
            if p.is_file():
                return p
    raise ValueError('Photo report not found. Run Check_Progress.bat first, or supply the Excel or CSV path.')


def read_csv(path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or not {'Original image path','Needs'}.issubset(reader.fieldnames):
            raise ValueError('Expected the Original image path and Needs columns from Check_Progress.bat.')
        return list(reader)


def write_csv(path, rows):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=COLS)
        w.writeheader()
        w.writerows({k:csv_cell(row.get(k,'')) for k in COLS} for row in rows)


def normalized(x):
    return (x or '').replace('/',chr(92)).lower()


def proxy_like(it, row):
    tokens=(it.get('model') or '').lower().replace(chr(92),'/').split('/')
    stem=(it.get('name') or '').lower()
    return ('proxy' in tokens or 'proxies' in tokens or stem.startswith('proxy_')
            or 'proxy' in (row.get('Capture notes') or '').lower())


def blank_rest(target, result):
    return f'Blank Side {result+1}: the capture found no usable object after trimming ({target}).'


def failure_state(record, reason, target):
    record.update({'Status':'Queued', 'Attempts':int(record['Attempts'])+1,
                   'Reason':reason,'Target':target,'Updated UTC':utc()})
    if record['Attempts']>=MAX_ATTEMPTS:
        record['Status']='Repeated failure'


def form_queue(source, catalogue, history, crashed, prior):
    log=capture_index(LOG)
    nested=nested_model_paths()
    result=[]
    seen=set()
    for sheet in sorted(source, key=lambda r: r.get('Needs','').strip() not in ('Side 1','Side 2')):
        wants=sheet.get('Needs','').strip()
        if wants not in MISSING and wants != 'Verify side':
            continue
        ref=sheet['Original image path']
        if not ref or ref in seen:
            continue
        seen.add(ref)
        if ref not in catalogue:
            # Stale report rows are review items, never matched by a fuzzy name.
            for view in MISSING.get(wants,(None,)):
                r={k:sheet.get(k,'') for k in COLS}
                r.update(Side='Review' if view is None else str(view+1),Status='Review',
                         Attempts=0,Reason='No exact image key in the current catalogue; regenerate the report.')
                result.append((ref,view,r,None))
            continue
        it=catalogue[ref]
        live=dict(zip(FIELDS,object_report(it,log,crashed,False)))
        opted_proxy=sheet.get('Retake proxy','').strip().lower() in ('yes','y','true','1')
        marked_proxy=proxy_like(it,sheet)
        has_issue=bool(live['Blank sides in log'] or live['Spawn failures in log']
                       or 'Crash recorded' in live['Capture notes']
                       or any(r.get('stuck') for r in log[0].get(ref,())))
        if wants in ('Side 1 and Side 2','One decal image') and not (has_issue or opted_proxy or marked_proxy or ref in prior):
            continue  # fresh objects belong in the normal missing-photo batch
        decal=(wants=='One decal image')
        good={v for v in (0,1) if live.get(f'Catalogue Side {v+1}') or live.get(f'Local unlisted Side {v+1}')}
        good.update(history.get(ref,{}))
        cls=live.get('Class') or ''
        base=full_model_path(it.get('model'),nested)
        cls = cls if re.fullmatch('[A-Za-z][A-Za-z0-9_]*',cls) else ''
        # Use the real class or known alias first, and only a complete dz path as model fallback.
        targets=list(dict.fromkeys(x for x in (cls if not cls.startswith('PA_') else '',base,cls) if x))
        allowed_proxy=(bool(cls) or bool(good) or opted_proxy)
        for view in MISSING.get(wants,(None,)):
            name={'Category':it['category'],'Subcategory':it.get('sub',''),'Object':it['name'],
                  'Original image path':ref,'Side':'Decal' if decal else 'Review' if view is None else f'Side {view+1}'}
            previous=prior.get(ref,{}).get(str(view),{})
            row={**name,'Status':'Queued','Attempts':previous.get('Attempts',0),
                 'Reason':previous.get('Reason',''),'Target':previous.get('Target',''),
                 'Photo path':previous.get('Photo path',''),'Updated UTC':previous.get('Updated UTC','')}
            # A newly published or already captured photo always beats a stale failure.
            if view in good or (decal and live['Catalogue coverage']=='Decal complete'):
                row.update(Status='Already covered',Reason='',**{'Photo path':history.get(ref,{}).get(view)
                    or live.get(f'Catalogue Side {view+1}') or live.get(f'Local unlisted Side {view+1}')
                    or live.get('Decal / unverified paths') or ''})
            elif row['Attempts']>=MAX_ATTEMPTS:
                row['Status']='Repeated failure'
            elif view is None:
                row.update(Status='Review',Reason='Angle is unverified; no retake chosen automatically.')
            elif not targets:
                row.update(Status='Review',Reason='No usable class or full dz model path.')
            elif marked_proxy and not allowed_proxy:
                row.update(Status='Review',Reason='Model-only proxy. Confirm it is standalone by setting Retake proxy to Yes.')
            else:
                available=[t for t in targets if normalized(t) not in crashed]
                if not available:
                    row.update(Status='Review',Reason='All known targets previously crashed DayZ on this PC.')
                elif (previous.get('Reason') or '').startswith('Could not spawn'):
                    row['Target']=next((t for t in available if t != previous.get('Target')),available[0])
                else:
                    row['Target']=available[0]
            result.append((ref,view,row,it))
    return result


def append_json(path,row):
    with path.open('a',encoding='utf-8') as f:
        f.write(json.dumps(row,ensure_ascii=False)+'\n')
        f.flush()
        os.fsync(f.fileno())


def log_rows(path):
    if path.is_file():
        with path.open(encoding='utf-8',errors='replace') as f:
            for line in f:
                try: yield json.loads(line)
                except ValueError: continue


def staged_windows_capture(profile, stage_log, studio):
    subprocess.run([sys.executable,str(Path(__file__).resolve()),'--worker',str(stage_log),'--profile',str(profile)],
                   cwd=ROOT,timeout=1800,check=True)


def execute_batch(rows, profile, work, studio):
    # Use the existing Studio mission and capture program, but isolate every picture until
    # it is known to be one of the angles actually requested by the report.
    plan = {}
    jobs = defaultdict(dict)
    for ref,view,row,it in rows:
        jobs[(ref,row['Target'],row['Side']=='Decal')][view]=row
    decal = next(iter(jobs))[2]
    planfile=HERE/'capture_plan.json'
    listfile=profile/'pa_studio_list.txt'
    modefile=profile/'pa_studio_mode.txt'
    affected=[planfile,listfile,modefile]
    previous={p:p.read_bytes() if p.is_file() else None for p in affected}
    with tempfile.TemporaryDirectory(prefix='pa_retake_stage_',dir=work) as temp:
        staging=Path(temp)
        stage_log=staging/'capture.jsonl'
        lines=[]
        for n,((ref,target,_), requested) in enumerate(jobs.items()):
            entry={'id':str(n), 'spawn':target, 'file':str(staging/f'{n}.jpg'), 'imgs':[ref]}
            if decal:
                entry['decal']=True
                item=next(r[3] for r in rows if r[0]==ref)
                if len(item.get('size') or [])==3:
                    entry['axis']=min(range(3),key=lambda axis:item['size'][axis])
            plan[str(n)]=entry
            extra=f"||{entry['axis']}" if 'axis' in entry else ''
            lines.append(f'{n}|{target}{extra}\n')
        ran=False
        code=''
        prior_crashes=crashed_spawns(str(profile))
        try:
            with listfile.open('w',encoding='utf-8',newline='\r\n') as f: f.writelines(lines)
            planfile.write_text(json.dumps(plan),encoding='utf-8')
            if decal: modefile.write_text('decal\n',encoding='utf-8')
            else: modefile.unlink(missing_ok=True)
            install_mission(studio)
            ran=True
            start_studio(studio)
            staged_windows_capture(profile,stage_log,studio)
        except (subprocess.SubprocessError,OSError,SystemExit) as e:
            code=str(e)
        finally:
            if ran: close_game()
            for p,orig in previous.items():
                if orig is None: p.unlink(missing_ok=True)
                else: p.write_bytes(orig)
        traces=defaultdict(list)
        for r in log_rows(stage_log):
            names=r.get('imgs') or ()
            if names: traces[(names[0],normalized(r.get('spawn'))) ].append(r)
        # Spawn-failure log lines lack imgs. Match that uniquely targeted spawn within the job.
        failures={normalized(r.get('spawn')) for r in log_rows(stage_log) if r.get('spawn_failed')}
        new_crashes=crashed_spawns(str(profile))-prior_crashes
        changed=0
        for (ref,target,_), requested in jobs.items():
            recs=traces[(ref,normalized(target))]
            for view,row in requested.items():
                candidates=[r for r in recs if r.get('file') and r.get('view',0)==view]
                if candidates:
                    shot=Path(candidates[-1]['file'])
                    if shot.is_file() and shot.parent.resolve()==staging.resolve():
                        token=sha256(ref.encode('utf-8')).hexdigest()[:18]
                        # Never overwrite any original or previous retake.
                        import uuid
                        fn=f'{token}_{uuid.uuid4().hex[:8]}' + ('_2' if view==1 else '') + '.jpg'
                        dest=Path('assets/model-images-studio/_retakes') / fn
                        (ROOT/dest).parent.mkdir(parents=True,exist_ok=True)
                        with (ROOT/dest).open('xb') as fout,shot.open('rb') as fin:
                            shutil.copyfileobj(fin,fout)
                        append_json(LOG,{**candidates[-1],'file':dest.as_posix(),
                                         'retakeReport':True,'retakeUtc':utc()})
                        row.update(Status='Captured locally',Attempts=int(row['Attempts'])+1,
                                   Reason='',**{'Photo path':dest.as_posix(),'Updated UTC':utc()})
                        changed+=1
                        continue
                k=normalized(target)
                if k in failures:
                    failure_state(row,f'Could not spawn: {target}',target)
                elif k in new_crashes:
                    failure_state(row,f'DayZ recorded a crash while spawning {target}',target)
                elif any(r.get('empty') and r.get('view',0)==view for r in recs):
                    failure_state(row,blank_rest(target,view),target)
                elif any(r.get('stuck') and r.get('view',0)==view for r in recs):
                    failure_state(row,f'Studio repeated the previous frame on Side {view+1} ({target}).',target)
                else:
                    row['Reason']='Not confirmed. No capture result for this side.'
                    continue
                changed+=1
        return changed,code


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--report',default='')
    ap.add_argument('--limit',type=int,default=0,help='maximum distinct objects in this run')
    ap.add_argument('--plan',action='store_true')
    ap.add_argument('--profile',type=Path,default=Path(profile_dir()))
    ap.add_argument('--studio',default=DEFAULT_STUDIO)
    ap.add_argument('--worker',type=Path,help=argparse.SUPPRESS)
    a=ap.parse_args()
    if a.worker:
        import capture
        capture.LOG=str(a.worker)
        sys.argv=[sys.argv[0],'--profile',str(a.profile),'--wait-window','90']
        capture.main()
        return
    report=choose_report(a.report)
    book=report if report.suffix.lower()=='.xlsx' else report.with_name(report.stem+'-Retakes.xlsx')
    # Keep run state beside the report, not in the Git checkout's shared capture logs.
    work=report.with_name(report.stem+'-RetakeData')
    source=report
    temp=tempfile.TemporaryDirectory(prefix='pa_retake_report_')
    if report.suffix.lower()=='.xlsx':
        source=Path(temp.name)/'export.csv'
        excel('Read',report,source)
    reader=read_csv(source)
    items={it['img']:it for it in json.loads(CAT.read_text(encoding='utf-8'))['items']}
    preexisting=defaultdict(dict)
    for r in log_rows(LOG):
        if r.get('retakeReport') and r.get('file') and (ROOT/r['file']).is_file():
            for ref in r.get('imgs',[]): preexisting[ref][r.get('view',0)]=r['file']
    state=work/'attempts.json'
    previous=json.loads(state.read_text(encoding='utf-8')) if state.is_file() else {}
    rows=form_queue(reader,items,preexisting,crashed_spawns(str(a.profile)),previous)
    print(f'Report: {report}\nWorkbook: {book}')
    print('Sides by status:',dict(Counter(row['Status'] for _,_,row,_ in rows)))
    if a.plan:
        for _,_,r,_ in [r for r in rows if r[2]['Status']=='Queued'][:8]:
            print(f"  {r['Object']} / {r['Side']}: {r['Target']}")
        return
    if os.name!='nt' or not a.profile.is_dir():
        raise ValueError('Run on the Windows DayZ Studio PC, with a valid DayZ profile.')
    work.mkdir(exist_ok=True)
    lock=a.profile/'pa_retake_report.lock'
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError(f'A retake may already be running. Only remove {lock} if no retake is active.')
    queue_csv=work/'retake-status.csv'
    failed_csv=work/'repeated-failures.csv'
    def save():
        snapshot=defaultdict(dict)
        for ref,view,row,it in rows: snapshot[ref][str(view)]=row
        tmp=state.with_suffix('.tmp')
        tmp.write_text(json.dumps(snapshot,ensure_ascii=False),encoding='utf-8')
        tmp.replace(state)
        write_csv(queue_csv,[r[2] for r in rows])
        write_csv(failed_csv,[r[2] for r in rows if r[2]['Status']=='Repeated failure'])
        excel('Write',book,source,queue_csv,failed_csv,generated=report!=book)
    try:
        if report==book:
            backup=report.with_name(report.stem+'.before-retake.xlsx')
            if not backup.exists(): shutil.copy2(report,backup)
        save()
        selected=set()
        for r in rows:
            if r[2]['Status']=='Queued' and (not a.limit or len(selected)<a.limit): selected.add(r[0])
        while True:
            eligible=[r for r in rows if r[0] in selected and r[2]['Status']=='Queued']
            if not eligible: break
            if (HERE/'STOP_RETAKES.txt').exists():
                print('Stopped between batches: STOP_RETAKES.txt exists.')
                break
            tasklist=subprocess.run(['tasklist','/FI','IMAGENAME eq DayZ_x64.exe'],capture_output=True,text=True,check=True)
            if 'dayz_x64.exe' in tasklist.stdout.lower(): raise ValueError('Close DayZ before starting or resuming this retake.')
            mode=eligible[0][2]['Side']=='Decal'
            batchrefs=set()
            targets={}
            batch=[]
            for r in eligible:
                if (r[2]['Side']=='Decal')!=mode: continue
                if r[0] not in batchrefs and len(batchrefs)>=12: break
                target=normalized(r[2]['Target'])
                if target in targets and targets[target]!=r[0]:
                    continue  # a spawn failure has no row id in the mission's log
                targets[target]=r[0]
                batchrefs.add(r[0])
                batch.append(r)
            changed,error=execute_batch(batch,a.profile,work,a.studio)
            save()
            print('Workbook updated:', dict(Counter(r[2]['Status'] for r in rows)))
            if not changed or error:
                raise ValueError(error or 'Studio returned no confirmed results. Check DayZ and the capture window. The workbook was saved.')
            # Calculate next retry against the outcome of this batch, not a stale initial plan.
            for ref,view,row,it in batch:
                if row['Status']=='Queued' and row['Reason'].startswith('Could not spawn'):
                    cls=row['Target']
                    p=full_model_path(it.get('model'),nested_model_paths()) if it else None
                    if p and normalized(p)!=normalized(cls) and normalized(p) not in crashed_spawns(str(a.profile)):
                        row['Target']=p
        print(f'Photos stay local. Workbook: {book}')
    finally:
        lock.rmdir()


if __name__=='__main__':
    try:
        main()
    except (ValueError,OSError,subprocess.CalledProcessError) as e:
        sys.exit(f'Retake stopped: {e}')
