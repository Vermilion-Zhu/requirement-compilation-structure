"""Redraw the three presentation figures from CSV. Requires Pillow and Microsoft YaHei."""
import csv
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "charts"
OUT.mkdir(exist_ok=True)
INK, GRAY, LINE = "#112b45", "#526980", "#d8e3eb"
TEAL, BLUE, GOLD = "#00796e", "#3764ae", "#b95822"


def data(name):
    with (ROOT / "data" / (name + ".csv")).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def label(x, y, text, size=30, color=INK, bold=False, anchor="lm"):
    font = ImageFont.truetype("msyhbd.ttc" if bold else "msyh.ttc", size)
    draw.text((x, y), str(text), fill=color, font=font, anchor=anchor)


def page(tag, title, subtitle, footer):
    global img, draw
    img = Image.new("RGB", (1920, 1080), "white")
    draw = ImageDraw.Draw(img)
    label(96, 75, tag, 26, TEAL, True)
    label(96, 156, title, 58, bold=True)
    label(96, 245, subtitle, 31, GRAY)
    draw.line((96, 957, 1820, 957), LINE, 2)
    label(96, 1005, footer, 25, GRAY)


def bars(x, y, width, v, bound, title, color):
    draw.rounded_rectangle((x, y-15, x+width, y+15), 10, "#edf2f6")
    draw.rounded_rectangle((x, y-15, x+width*v/bound, y+15), 10, color)
    label(x+width+22, y, title, 30, color, True)


early = [t for t in data("early_tasks") if t["track"] == "lite" and t["task"].startswith("BookStack")]
page("01    /    ARC-BENCH LITE     ·     BOOKSTACK", "同样通过全部测试，生成时间从 71 分钟降到 10 分钟",
     "早期平台记录   /   BookStack 单任务   /   按提交时间排序",
     "来源   midterm-pre/score/lite_score_detail.txt     ·     版本和配置同时变化，单次提交不构成受控消融。")
for x, header in [(96,'提交'), (545,'测试通过率'), (1190,'单任务耗时')]:
    label(x,325,header,29,GRAY,True)
names = ["First Deployable","Full-hooked + E2E","Baseline Test","Semantics","IR amended","Breadcrumb","Light","05b"]
assert len(early)==len(names)
for i,(name,t) in enumerate(zip(names,early)):
    y=398+71*i
    label(96,y,name,31,bold=name in ['Breadcrumb','Light'])
    v=float(t['tests_pct'])
    bars(545,y,385,v,100,f"{v:g}%",TEAL)
    secs=int(t['runtime_s'])
    bars(1190,y,416,secs,max(int(r['runtime_s']) for r in early),f"{secs//60}m {secs%60:02d}s",BLUE)
img.save(OUT/"early-bookstack.png")

page("02    /    PLANNED LITE     ·     BOOKSTACK & KEEP","切批后的首请求恢复缓存命中，两项生成耗时都下降",
     "第 03 轮与第 04 轮   /   deepseek-flash · low   /   同一任务的需求指纹相同",
     "来源   batch_runs.csv 与 lite-batch-baseline.json     ·     缓存率按切批首请求输入量加权，耗时为生成阶段总时间。")
runs = {t["run"]:t for t in data("batch_runs")}
for i,(x,name) in enumerate([(96,"BookStack"),(1000,"Keep")]):
    label(x,348,name,45,bold=True)
    for j,(k,color) in enumerate([("03",BLUE),("04",TEAL)]):
        t=runs["plan_batch"+k+"_"+name.lower()]
        xx=x+285+255*j
        label(xx,442,"第 "+k+" 轮",30,color,True)
        vals=[t['official_passed']+' / '+t['official_total'],f"{float(t['transition_cache_pct']):.2f}%",
              f"{int(t['input_tokens'])-int(t['cached_input']):,}",f"{float(t['generation_s'])/60:.1f} min"]
        for row,value in enumerate(vals):
            label(xx,540+row*109,value,38,color,True)
    for row,key in enumerate(["官方通过","切批命中率","未缓存输入量","生成耗时"]):
        label(x,540+row*109,key,29,GRAY)
        draw.line((x,488+row*109,x+780,488+row*109),LINE,2)
img.save(OUT/"batch-cache.png")

page("03    /    COMPETITION TRACK     ·     LITE 15d","公开六项通过 91.65%，盲测两项通过 48.0%",
     "单份 15d 发布包   /   总通过 568 / 715   /   右侧为各任务相对 15c 的通过数变化",
     "来源   README 中的 15d 平台记录     ·     逐任务通过率按用例计算，平台综合得分 97.18 与通过率分开报告。")
for x, header in [(96,"任务"),(530,"测试通过率"),(1430,"通过数"),(1695,"变化")]:
    label(x,325,header,28,GRAY,True)
for i,(name,t) in enumerate(zip(["12306","BookStack","Ctrip","Keep","PrestaShop","Stack Overflow","GitHub","Spreadsheet"],data("competition_tasks"))):
    y=400+i*70+(24 if i>=6 else 0)
    color=TEAL if i<6 else GOLD
    label(96,y,name,32,bold=True)
    value=float(t["tests_pct"])
    bars(530,y,680,value,100,f"{value:.1f}%",color)
    label(1430,y,t["passed"]+" / "+t["total"],30)
    delta=int(t["delta_vs_15c"])
    label(1695,y,f"{delta:+d}" if delta else "0",30,GOLD if delta<0 else INK,True)
    if i==5: draw.line((96,y+46,1810,y+46),LINE,2)
img.save(OUT/"competition-15d.png")
