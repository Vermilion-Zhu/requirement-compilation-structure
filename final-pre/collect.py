"""Extract observed results. Usage: python final-pre/collect.py PATH_TO_ORIGINAL_OUTPUT."""
import argparse
import csv
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "midterm-pre"))
import parse_details as mid
import analyze_submissions as history
sys.path.insert(0, str(ROOT / 'scripts'))
from summarize_batch_runs import usage as sum_usage, official_result

def write(name, rows):
    target = HERE / 'data' / (name + '.csv')
    target.parent.mkdir(exist_ok=True)
    with target.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    print(target.name, len(rows))


def early(raw):
    submissions, tasks, seen = [], [], set()
    for track, filename in [('web','web_score_details.txt'), ('lite','lite_score_detail.txt')]:
        source = ROOT / 'midterm-pre/score' / filename
        lines = [s.strip() for s in source.read_text(encoding='utf-8').splitlines()]
        starts = [i for i, line in enumerate(lines) if mid.DATE.fullmatch(line)]
        for i, j in zip(starts, starts[1:]+[len(lines)+1]):
            row = mid.parse_block(lines[i-1], lines[i], lines[i:j-1])
            uid = track + datetime.strptime(row['date'], '%Y/%m/%d %H:%M:%S').strftime('-%Y%m%d-%H%M%S')
            if uid in seen:
                continue
            seen.add(uid)
            active = [t for t in row['tasks'] if t['run']]
            submissions.append(dict(id=uid, track=track, name=row['name'], archive=row['archive'], release_version=None,
                score=row['score'], passed=row['tests_passed'], total=row['tests_total'],
                runtime_s=row['runtime_s'], tokens=row['tokens'], cost_cny=row['model_cost_cny'],
                tasks_run=len(active), source=f'midterm-pre/score/{filename}#L{i}'))
            for t in active:
                tasks.append(dict(id=uid, track=track, name=row['name'], task=t['task'],
                    **{k:v for k,v in t.items() if k not in ('task','run')}))
    history.OUTPUT = raw
    for r in history.build_rows():
        if not r["excluded"]:
            for item in submissions:
                if item["name"] == r["name"] and item["track"] == r["competition"]:
                    item["release_version"] = r["release_version"]
            continue
        local = datetime.fromisoformat(r['date']) + timedelta(hours=8)
        submissions.append(dict(id=r['competition']+local.strftime('-%Y%m%d-%H%M%S'),
            track=r['competition'], name=r['name'] if '@' not in r['name'] else '',
            archive=r['zip'], release_version=r['release_version'], score=r['score'], source=f"output/ArcBench_{r['competition']}_scores.html"))
    assert len(submissions)==29 and len(tasks)==30, (len(submissions),len(tasks))
    write("early_submissions", sorted(submissions, key=lambda r:r['id']))
    write("early_tasks",tasks)


def competition():
    lines = (ROOT / 'README.md').read_text(encoding='utf-8').splitlines()
    tasks, versions = [], []
    for number, line in enumerate(lines,1):
        if not line.startswith('| '):
            continue
        parts=[v.replace('**','').replace(chr(96),'').strip() for v in line.strip('|').split('|')]
        if len(parts)==9 and parts[1] in ('常规','竞赛盲测'):
            name,kind,counts,pct,features,score,tokens,cost,delta=parts
            passed,total=map(int,counts.split('/'))
            tasks.append(dict(version="15d", task=name, split=kind, passed=passed,total=total,
                tests_pct=pct.rstrip('%'), features_pct=features.rstrip('%'), task_score=score,
                tokens_m=tokens.rstrip('M'), cost_cny=cost.split()[0], runtime_s=None,
                delta_vs_15c=int(delta), passed_15c=passed-int(delta), source=f"README.md#L{number}"))
        if len(parts)==6 and re.fullmatch(r'1[0-5][a-z]',parts[0]) and parts[3].isdigit():
            tag,pub,blind,passed,pct,metrics=parts
            assert int(pub)+int(blind)==int(passed)
            nums=re.findall(r'\d+\.\d+',metrics)
            versions.append(dict(version=tag, public_passed=pub, public_total=515, blind_passed=blind,
                blind_total=200, passed=passed,total=715,tests_pct=pct.rstrip('%'),
                score=nums[0] if nums else None,tokens_m=nums[1] if nums else None,
                cost_cny=nums[2] if nums else None, runtime_s=27905 if tag=='15d' else None,
                source=f"README.md#L{number}"))
    assert len(tasks)==8 and len(versions)==10
    assert sum(t['passed'] for t in tasks)==568 and sum(t['passed_15c'] for t in tasks)==557
    write('competition_tasks',tasks)
    write('competition_versions',versions)


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def planned(raw):
    rows, links, cases, phases = [], [], [], []
    baseline = {r["directory"]:r for r in load(ROOT/'experiments/lite-batch-baseline.json')["runs"]}
    for folder in sorted(raw.glob("plan_batch0[1-5]_*")):
        if not folder.is_dir():
            continue
        arc = folder / 'template/.arc' if (folder/'template/.arc').is_dir() else folder / '.arc'
        if not (arc/'react-report.json').is_file():
            continue
        report = load(arc/'react-report.json')
        submission = load(arc/'react-submission.json')
        plan = report['plan']['batches']
        usage = report['usage']
        checks = report['batch_checks']
        event_path = arc / 'runner-events.jsonl'
        result = official_result(event_path) or {}
        passed, failed, pct = (result.get(k) for k in ('passed', 'failed', 'score'))
        for phase, calls in [
            ('test_generation', submission['test_generation']['attempts']),
            ('planning', [submission['plan']]),
            ('implementation', [report]),
            ('review', report.get('test_reviews', [])),
        ]:
            samples = [c.get('usage') or {} for c in calls]
            stats = sum_usage(samples) if samples and all('prompt_tokens' in s and 'completion_tokens' in s for s in samples) else {}
            phases.append(dict(run=folder.name, phase=phase, records=len(samples),
                input_tokens=stats.get('prompt_tokens'), output_tokens=stats.get('completion_tokens'),
                cached_input=stats.get('cached_tokens'), uncached_input=stats.get('uncached_tokens')))
        cache = report.get('transition_cache') or baseline.get(folder.name,{}).get("transition_cache") or {}
        obls = report.get('obligations')
        builds = report.get('builds',{})
        sched = report.get('scheduling',{})
        rows.append(dict(run=folder.name, source='output/'+arc.relative_to(raw).as_posix(),
            official_passed=passed, official_total=passed+failed if passed is not None else None,
            official_pct=pct, official_time=result.get('timestamp'), internal_status=report['status'], model=report['model']['name'],
            reasoning=report['model']['reasoning'],generation_s=round(submission['elapsed_seconds'],3),
            implementation_s=round(report['elapsed_seconds'],3),steps=report['steps'],
            batches=len(plan),batches_passed=sum(b['status']=='PASSED' for b in plan),
            checks=len(checks),input_tokens=usage['prompt_tokens'],output_tokens=usage['completion_tokens'],
            cached_input=usage.get('cached_tokens'),cache_pct=round(100*usage['cached_tokens']/usage['prompt_tokens'],3)
                if usage.get('cached_tokens') is not None and usage['prompt_tokens'] else None,
            transition_cache_pct=round(100*cache['hit_rate'],3) if cache.get('hit_rate') is not None else None,
            transition_reconstructed=cache.get("reconstructed",False) if cache else None,
            obligations=len(obls) if obls is not None else None,
            bound=sum(bool(o['case']) for o in obls) if obls is not None else None,
            regression_cases=sum(len(b['regression_cases']) for b in checks) if obls is not None else None,
            regression_only_failures=report.get('regression_only_failures'), builds=builds.get('executed'),
            reused=builds.get('reused'), deferred=len(sched['deferred_batches']) if sched else None,
            recovered=len(sched['recovered_batches']) if sched else None, cost_cny=None,
            requirement_sha256=report['input']['requirement_sha256'],source_sha256=report['framework']['source_sha256']))
        if folder.name=='plan_batch04_bookstack':
            for item in obls:
                links.append({k:item[k] for k in ('id','provider_requirement','provider_source','provider_batch',
                    'consumer_requirement','consumer_source','consumer_batch','behavior','binding')} | {
                    'provider_case':item['case']['title'],'provider_case_source':item['case']['source'],
                    'last_status':item['last_evidence']['status'],'last_step':item['last_evidence']['step']})
            for b in checks:
                for x in b['result'].get('acceptance',{}).get('cases',[]):
                    cases.append(dict(step=b['step'],batch=b['batch'],stage=b['stage'],title=x['title'],
                                      status=x['status'],regression=x['title'] in b['regression_cases'],
                                      application_sha256=b['application_sha256']))
    assert len(rows)>=9 and len(links)==19
    write('batch_runs',rows)
    write('batch_phases',phases)
    write('bookstack_obligations',links)
    write('bookstack_checks',cases)


def latex():
    """Produce standalone tabular fragments for use with booktabs in the course template."""
    def rows(name):
        with (HERE/'data'/(name+'.csv')).open(encoding='utf-8-sig') as f:
            return list(csv.DictReader(f))
    target = HERE / "tables"
    target.mkdir(exist_ok=True)
    def table(name, heading, records):
        lines = [r"\begin{tabular}{@{}l" + "r"*(len(heading)-1) + r"@{}}", r"\toprule",
                 ' & '.join(heading)+r" \\",r"\midrule"]
        lines += [' & '.join(values)+r" \\" for values in records]
        lines += [r"\bottomrule",r"\end{tabular}"]
        (target/(name+'.tex')).write_text('\n'.join(lines)+'\n',encoding='utf-8')
    names = ["Railway", "BookStack", "Ctrip", "Keep", "PrestaShop", "Stack Overflow", "GitHub", "Spreadsheet"]
    table("competition",["Task","15c","15d","Total"],
          [[name,r['passed_15c'],r['passed'],r['total']] for name,r in zip(names,rows('competition_tasks'))]
          + [[r"\midrule All","557","568","715"]])
    table("batches",["Task","Round","Pass","Gen. (s)"],
          [[r['run'].split('_')[-1].title().replace('Bookstack','BookStack'),r['run'][10:12],r['official_passed']+'/'+r['official_total'],
            str(round(float(r['generation_s'])))] for r in rows("batch_runs") if r['official_passed']])
    table("early",["Lite run",r"Tests (\%)","Time (s)","Tokens (M)"],
          [[name,r['tests_pct'],r['runtime_s'],f"{int(r['tokens'])/1e6:.3f}"] for name,r in
           zip(["First","Hooks","Baseline","Semantics","IR","Breadcrumb","Light","05b"],
               [r for r in rows("early_tasks") if r['track']=="lite" and r['task'].startswith("BookStack")])])


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('output',type=Path)
    raw=p.parse_args().output.resolve()
    early(raw)
    competition()
    planned(raw)
    latex()
