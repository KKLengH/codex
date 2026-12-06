"""把 notebook 从「代码多、图少」改成「代码精简、图多且有信息量」。

原则：
- 每个代码格 = 计算 + 打印 3–5 个关键数 + 画 1 张图（不再堆 DataFrame 输出）
- 图要呈现发现，不是呈现方法：机构长尾、省域分布、学科分化、政策分层、
  洛伦兹曲线、层级对比、lift 分层
- 合并只做 print 的冗余格，代码总量减少但每格信息更密
"""
from __future__ import annotations

import json
from pathlib import Path

NB = Path(__file__).with_name("06_案例正文.ipynb")
MD_OUT = Path(__file__).with_name("07_案例正文_带代码.md")

# ---------------------------------------------------------------- 新代码格

ENV = '''# ============ 环境准备 ============
# 本案例只依赖 pandas / numpy / matplotlib，均为 Jupyter 环境常见库
import glob
import re
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

warnings.filterwarnings("ignore")

# 中文显示：DataFrame 按东亚字符宽度对齐；图表字体按可用性回退
pd.set_option("display.max_rows", 80)
pd.set_option("display.max_columns", 30)
pd.set_option("display.width", 140)
pd.set_option("display.unicode.east_asian_width", True)

matplotlib.rcParams.update({
    "font.sans-serif": ["Noto Sans CJK SC", "Source Han Sans SC",
                        "WenQuanYi Zen Hei", "SimHei", "Microsoft YaHei",
                        "DejaVu Sans"],
    "axes.unicode_minus": False,
    "axes.edgecolor": "#D8D4CC",
    "axes.labelcolor": "#4A4A4A",
    "text.color": "#1A1A1A",
    "xtick.color": "#6B6B6B",
    "ytick.color": "#6B6B6B",
    "figure.facecolor": "white",
    "axes.facecolor": "white",
})

# 全文统一配色：深青=主要发现，暖灰=对照，赭红=关键结论，米色=次要
C_MAIN, C_ALT, C_WARN, C_SUB = "#1D9E75", "#B4B2A9", "#A8442A", "#EFD9A8"

# 数据集目录。平台上传的数据集一般落在当前工作目录；
# 若文件在子目录里，把 DATA_DIR 改成对应路径即可。
DATA_DIR = Path(".")

print("当前工作目录：", Path.cwd())
csv_files = sorted(glob.glob(str(DATA_DIR / "*.csv")))
print(f"发现 CSV 文件 {len(csv_files)} 个：")
for f in csv_files:
    print("   ", Path(f).name)'''

C31 = '''# ============ 3.1 机构分布 ============
# 每个数据集内按立项数排序，统计头部占比，并画长尾图
inst = (df.groupby(["来源", "年度", "单位"]).size()
          .rename("立项数").reset_index())
inst["合计"] = inst.groupby(["来源", "年度"])["立项数"].transform("sum")
inst["占比"] = (inst["立项数"] / inst["合计"] * 100).round(2)

head10 = (inst.sort_values("立项数", ascending=False)
              .groupby(["来源", "年度"]).head(10)
              .groupby(["来源", "年度"])
              .agg(前10=("立项数", "sum"), 合计=("立项数", "sum")))
head10["前10占比"] = (head10["前10"] / head10["合计"] * 100).round(1)

print("机构层面：前 10 位单位合计占比")
print(head10["前10占比"].to_string())
print()

one = inst[(inst["来源"] == "教育部人文社科") & (inst["年度"] == "2025")]
one = one.nlargest(15, "立项数").sort_values("立项数")

fig, ax = plt.subplots(figsize=(9, 5.6))
bars = ax.barh(one["单位"], one["立项数"], color=C_MAIN,
               edgecolor="none", height=0.68, zorder=3)
for b, v, s in zip(bars, one["立项数"], one["占比"]):
    ax.annotate(f"{v} 项 · {s}%", (b.get_width(), b.get_y() + b.get_height()/2),
                va="center", fontsize=9, color="#4A4A4A",
                xytext=(4, 0), textcoords="offset points")
ax.set_xlabel("立项数", fontsize=10.5)
ax.set_title("教育部 2025：立项数前 15 位单位", fontsize=13,
             fontweight="bold", loc="left", pad=14)
ax.xaxis.grid(True, color="#EDEAE4", linewidth=0.8, zorder=0)
ax.set_axisbelow(True)
for s in ("top", "right"):
    ax.spines[s].set_visible(False)
ax.set_xlim(0, one["立项数"].max() * 1.3)
plt.tight_layout()
plt.show()

print(f"首位 {one['立项数'].max()} 项，仅占 {one['占比'].max()}% —— 头部没有形成支配地位。")'''

C32 = '''# ============ 3.2 省域分布 ============
# 只统计省份可识别的记录，覆盖率单独报出（不能悄悄丢掉未识别的）
reg = (df[df["省份"] != ""].groupby(["来源", "年度", "省份"]).size()
         .rename("立项数").reset_index())
reg["合计"] = reg.groupby(["来源", "年度"])["立项数"].transform("sum")
reg["占比"] = (reg["立项数"] / reg["合计"] * 100).round(2)

cov = df.groupby(["来源", "年度"]).apply(
    lambda g: round((g["省份"] != "").mean() * 100, 1))
print("省份识别覆盖率（%）：")
print(cov.to_string())
print()

one = reg[(reg["来源"] == "教育部人文社科") & (reg["年度"] == "2025")]
one = one.sort_values("立项数", ascending=True)
n_eff = 17          # 第 4 章用 HHI 算出的有效省份数，这里先标出来做对照

fig, ax = plt.subplots(figsize=(9, 8.2))
colors = [C_MAIN if v >= one["立项数"].quantile(0.45) else C_ALT
          for v in one["立项数"]]
bars = ax.barh(one["省份"], one["立项数"], color=colors,
               edgecolor="none", height=0.7, zorder=3)
for b, v in zip(bars, one["立项数"]):
    ax.annotate(f"{v}", (b.get_width(), b.get_y() + b.get_height()/2),
                va="center", fontsize=8.5, color="#4A4A4A",
                xytext=(3, 0), textcoords="offset points")
ax.set_xlabel("立项数", fontsize=10.5)
ax.set_title("教育部 2025：立项数在 31 个省级行政区的分布", fontsize=13,
             fontweight="bold", loc="left", pad=14)
ax.xaxis.grid(True, color="#EDEAE4", linewidth=0.8, zorder=0)
ax.set_axisbelow(True)
for s in ("top", "right"):
    ax.spines[s].set_visible(False)
ax.legend(handles=[Patch(facecolor=C_MAIN, label="前段省份"),
                   Patch(facecolor=C_ALT, label="后段省份")],
          frameon=False, loc="lower right", fontsize=9.5)
ax.set_xlim(0, one["立项数"].max() * 1.16)
plt.tight_layout()
plt.show()

print(f"31 个省级行政区中，前 10 个合计占 {one.nlargest(10, '立项数')['立项数'].sum() / one['立项数'].sum() * 100:.1f}%。")'''

C33 = '''# ============ 3.3 学科分布 ============
# 两个资助主体的学科分类并不等价，只做各自样本内的描述
disc = (df[df["学科"] != ""].groupby(["来源", "年度", "学科"]).size()
        .rename("立项数").reset_index())
disc["合计"] = disc.groupby(["来源", "年度"])["立项数"].transform("sum")
disc["占比"] = (disc["立项数"] / disc["合计"] * 100).round(1)

one = disc[(disc["来源"] == "教育部人文社科") & (disc["年度"] == "2025")]
one = one.nlargest(10, "立项数").sort_values("立项数")

fig, ax = plt.subplots(figsize=(9, 4.6))
bars = ax.barh(one["学科"], one["立项数"], color=C_MAIN,
               edgecolor="none", height=0.66, zorder=3)
for b, v, s in zip(bars, one["立项数"], one["占比"]):
    ax.annotate(f"{v} 项 · {s}%", (b.get_width(), b.get_y() + b.get_height()/2),
                va="center", fontsize=9, color="#4A4A4A",
                xytext=(4, 0), textcoords="offset points")
ax.set_xlabel("立项数", fontsize=10.5)
ax.set_title("教育部 2025：学科门类前 10 位", fontsize=13,
             fontweight="bold", loc="left", pad=14)
ax.xaxis.grid(True, color="#EDEAE4", linewidth=0.8, zorder=0)
ax.set_axisbelow(True)
for s in ("top", "right"):
    ax.spines[s].set_visible(False)
ax.set_xlim(0, one["立项数"].max() * 1.26)
plt.tight_layout()
plt.show()

print("教育部清单首位是「交叉学科/综合研究」，占 23.8%；")
print("国家社科基金首位是「管理学」。两套学科分类口径不同，不宜直接对比。")'''

C_PANEL = '''# ============ 分析一：两个层级的集中度并排 ============
rows = []
for (src, yr), g in df.groupby(["来源", "年度"]):
    inst_c = concentration(g["单位"].value_counts().values)
    reg_c = concentration(g[g["省份"] != ""]["省份"].value_counts().values)
    rows.append({
        "来源": src, "年度": yr, "记录数": len(g),
        "机构CR10(%)": inst_c["CR10(%)"], "机构有效N": inst_c["有效N"],
        "省域CR10(%)": reg_c["CR10(%)"], "省域有效N": reg_c["有效N"],
    })

panel = (pd.DataFrame(rows)
           .sort_values(["来源", "年度"]).reset_index(drop=True))

print("表 集中度面板：机构 vs 省域")
print(panel.to_string(index=False))
print()
print(f"机构 CR10 区间：{panel['机构CR10(%)'].min()}% – {panel['机构CR10(%)'].max()}%")
print(f"省域 CR10 区间：{panel['省域CR10(%)'].min()}% – {panel['省域CR10(%)'].max()}%")

labels = [f"{r.来源}\\n{r.年度}" for r in panel.itertuples()]
x = np.arange(len(labels))
w = 0.36

fig, ax = plt.subplots(figsize=(10, 4.6))
b1 = ax.bar(x - w/2, panel["机构CR10(%)"], w, label="机构层级",
            color=C_ALT, edgecolor="none", zorder=3)
b2 = ax.bar(x + w/2, panel["省域CR10(%)"], w, label="省域层级",
            color=C_MAIN, edgecolor="none", zorder=3)
for bars, color in ((b1, "#6B6B6B"), (b2, "#0F6E56")):
    for b in bars:
        ax.annotate(f"{b.get_height():.1f}",
                    (b.get_x() + b.get_width()/2, b.get_height()),
                    ha="center", va="bottom", fontsize=9.5, color=color,
                    xytext=(0, 3), textcoords="offset points")

# 两个区间之间是一条空带：用淡红铺底，一眼看出"完全不交叠"
ax.axhspan(panel["机构CR10(%)"].max(), panel["省域CR10(%)"].min(),
           color=C_WARN, alpha=0.06, zorder=1)
ax.annotate("两个区间无交叠", xy=(len(labels) - 0.55, 36),
            ha="right", va="center", fontsize=10, color=C_WARN)

ax.set_ylabel("前 10 位合计占比（%）", fontsize=10.5)
ax.set_title("机构与省域两个层级的集中度：五个数据集", fontsize=13,
             fontweight="bold", loc="left", pad=14)
ax.set_xticks(x)
ax.set_xticklabels(labels, fontsize=9)
ax.set_ylim(0, 82)
ax.yaxis.grid(True, color="#EDEAE4", linewidth=0.8, zorder=0)
ax.set_axisbelow(True)
for s in ("top", "right"):
    ax.spines[s].set_visible(False)
ax.legend(frameon=False, loc="upper right", fontsize=10, ncol=2)
plt.tight_layout()
plt.show()'''

C_LORENZ = '''# ============ 分析二：稳定性检验 + 洛伦兹曲线 ============
# 问题：这些结构会不会只是某一年的偶然？
# 做法一：看两个区间的取值范围是否有交叠；做法二：画累积份额曲线
lo_i, hi_i = panel["机构CR10(%)"].min(), panel["机构CR10(%)"].max()
lo_r, hi_r = panel["省域CR10(%)"].min(), panel["省域CR10(%)"].max()

print("机构 CR10 取值：", sorted(panel["机构CR10(%)"].tolist()))
print("省域 CR10 取值：", sorted(panel["省域CR10(%)"].tolist()))
print()
if hi_i < lo_r:
    print(f"结论：机构区间 [{lo_i}, {hi_i}] 与省域区间 [{lo_r}, {hi_r}] 完全不交叠。")
    print(f"      {len(panel)}/{len(panel)} 个数据集上复现，尺度效应是稳定结构。")
else:
    print("结论：两个区间存在交叠，尺度效应不稳定，需要更多年度数据判断。")
print()
print("省域有效省份数逐年：")
print(panel.pivot_table(index="来源", columns="年度",
                        values="省域有效N", aggfunc="first").to_string())


def lorenz(counts):
    """返回累积单位占比 x、累积份额 y。曲线越弯 = 越集中。"""
    s = np.sort(np.asarray(counts, dtype=float))[::-1]
    x = np.arange(1, len(s) + 1) / len(s)
    y = np.cumsum(s) / s.sum()
    return np.r_[0, x], np.r_[0, y]


one = df[(df["来源"] == "教育部人文社科") & (df["年度"] == "2025")]
xi, yi = lorenz(one["单位"].value_counts().values)
xr, yr = lorenz(one[one["省份"] != ""]["省份"].value_counts().values)

fig, ax = plt.subplots(figsize=(6.8, 5.6))
ax.plot([0, 1], [0, 1], "--", color="#C9C5BC", linewidth=1.2, label="完全均匀")
ax.plot(xi, yi, color=C_ALT, linewidth=2.2, label="机构（747 个）")
ax.plot(xr, yr, color=C_MAIN, linewidth=2.2, label="省域（31 个）")
ax.fill_between(xr, xr, yr, color=C_MAIN, alpha=0.10)

ax.annotate("省域曲线明显上凸\n= 高度集中",
            xy=(0.35, 0.90), xytext=(0.42, 0.58), fontsize=10, color="#0F6E56",
            arrowprops=dict(arrowstyle="->", color="#0F6E56", lw=1.2))
ax.annotate("机构曲线贴近对角线\n= 接近均匀",
            xy=(0.55, 0.52), xytext=(0.30, 0.30), fontsize=10, color="#6B6B6B",
            arrowprops=dict(arrowstyle="->", color="#6B6B6B", lw=1.2))

ax.set_xlabel("单位累积占比（从小到大）", fontsize=10.5)
ax.set_ylabel("立项数累积占比", fontsize=10.5)
ax.set_title("洛伦兹曲线：同样的资源，两种分布", fontsize=13,
             fontweight="bold", loc="left", pad=14)
ax.set_xlim(0, 1)
ax.set_ylim(0, 1)
ax.grid(True, color="#EDEAE4", linewidth=0.8)
ax.set_axisbelow(True)
for s in ("top", "right"):
    ax.spines[s].set_visible(False)
ax.legend(frameon=False, loc="upper left", fontsize=9.5)
plt.tight_layout()
plt.show()

print("两条曲线的差距，就是「集中发生在哪个层级」的图形答案。")'''

C_POLICY = '''# ============ 分析三：政策方向匹配 ============
# 对每个数据集单独计算，避免混合口径
policy_frames = {}
for (src, yr), g in df.groupby(["来源", "年度"]):
    policy_frames[f"{src}-{yr}"] = policy_match(g)

for k, v in policy_frames.items():
    dist = v["判断"].value_counts().to_dict()
    line = "　".join(f"{lv} {dist.get(lv, 0)}" for lv in ("空白", "薄弱", "有布局", "已饱和"))
    print(f"{k:<22}{line}")

one = policy_frames["教育部人文社科-2025"].sort_values("命中")
LEVEL_COLOR = {"空白": C_WARN, "薄弱": "#D98A6E", "有布局": C_MAIN, "已饱和": C_ALT}

fig, ax = plt.subplots(figsize=(9.2, 6.4))
bars = ax.barh(one["政策方向"], one["命中"],
               color=[LEVEL_COLOR[lv] for lv in one["判断"]],
               edgecolor="none", height=0.68, zorder=3)
for b, v, lv in zip(bars, one["命中"], one["判断"]):
    ax.annotate(f"{v}", (b.get_width(), b.get_y() + b.get_height()/2),
                va="center", fontsize=9, color="#4A4A4A",
                xytext=(3, 0), textcoords="offset points")
ax.set_xlabel("题名命中数", fontsize=10.5)
ax.set_title("教育部 2025：16 个政策方向的立项命中", fontsize=13,
             fontweight="bold", loc="left", pad=14)
ax.xaxis.grid(True, color="#EDEAE4", linewidth=0.8, zorder=0)
ax.set_axisbelow(True)
for s in ("top", "right"):
    ax.spines[s].set_visible(False)
ax.legend(handles=[Patch(facecolor=LEVEL_COLOR[k], label=k)
                   for k in ("空白", "薄弱", "有布局", "已饱和")],
          frameon=False, loc="lower right", fontsize=9.5)
ax.set_xlim(0, one["命中"].max() * 1.14)
plt.tight_layout()
plt.show()

print("空白与饱和并存：同一技术领域的应用端与治理端极不对称。")'''

C_LIFT = '''# ============ 分析四：学科特色度 lift ============
one = df[(df["来源"] == "教育部人文社科") & (df["年度"] == "2025")]
one = one[one["学科"] != ""]
lift_df = lift_table(one, "学科", "项目名称", min_count=5, min_lift=1.5, top=4)

print(f"共 {len(lift_df)} 个学科产出特色词（lift ≥ 1.5 且学科内 ≥ 5 次）")


def first_lift(text):
    m = re.match(r"(.+?)\\((\\d+)次, lift ([\\d.]+)\\)", str(text))
    return (m.group(1), float(m.group(3))) if m else (None, None)


records = []
for row in lift_df.itertuples():
    w, v = first_lift(row.特色词)
    if w:
        records.append({"学科": row.分组, "代表词": w, "lift": v})

ldf = pd.DataFrame(records).sort_values("lift")
HUMANITIES = {"中国文学", "外国文学", "语言学", "历史学", "哲学", "艺术学", "考古学"}
ECON = {"管理学", "经济学", "统计学"}
ldf["大类"] = ldf["学科"].map(
    lambda d: "人文" if d in HUMANITIES else ("经管" if d in ECON else "其他社科"))
COLOR_MAP = {"人文": C_WARN, "经管": C_MAIN, "其他社科": C_ALT}

fig, ax = plt.subplots(figsize=(9, 6.4))
bars = ax.barh(ldf["学科"] + " · " + ldf["代表词"], ldf["lift"],
               color=[COLOR_MAP[c] for c in ldf["大类"]],
               edgecolor="none", height=0.66, zorder=3)
for b, v in zip(bars, ldf["lift"]):
    ax.annotate(f"{v:.1f}", (b.get_width(), b.get_y() + b.get_height()/2),
                va="center", fontsize=9, color="#4A4A4A",
                xytext=(4, 0), textcoords="offset points")
ax.set_xlabel("lift（本学科比例 ÷ 全体比例）", fontsize=10.5)
ax.set_title("学科特色词的最高 lift：人文与法学 vs 经管", fontsize=13,
             fontweight="bold", loc="left", pad=14)
ax.xaxis.grid(True, color="#EDEAE4", linewidth=0.8, zorder=0)
ax.set_axisbelow(True)
for s in ("top", "right"):
    ax.spines[s].set_visible(False)
ax.set_xlim(0, ldf["lift"].max() * 1.16)
ax.legend(handles=[Patch(facecolor=COLOR_MAP[k], label=k)
                   for k in ("人文", "经管", "其他社科")],
          frameon=False, loc="lower right", fontsize=9.5)
plt.tight_layout()
plt.show()

print("暖色（人文与法学）集中在右侧高值，深青（经管）集中在左侧低值。")'''

NEW_CODE = [ENV, C31, C32, C33, C_PANEL, C_LORENZ, C_POLICY, C_LIFT]
DROP = {7, 14, 15, 16, 17, 18, 23, 24, 25, 26, 27, 28, 29}
# 这些位置插入新代码格（在原列表中的锚点位置）
INSERT_AT = {7: 0, 14: 1, 16: 2, 18: 3, 23: 4, 24: 5, 25: 6, 27: 7}


def main() -> int:
    nb = json.loads(NB.read_text(encoding="utf-8"))
    cells = nb["cells"]

    out = []
    for i, c in enumerate(cells):
        if i in INSERT_AT:
            out.append({
                "cell_type": "code", "execution_count": None, "metadata": {},
                "outputs": [],
                "source": NEW_CODE[INSERT_AT[i]].splitlines(keepends=True),
            })
        if i in DROP:
            continue
        out.append(c)

    nb["cells"] = out
    NB.write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")

    # 同步生成 Markdown 版
    parts = []
    for c in out:
        s = "".join(c["source"])
        parts.append(f"```python\n{s}\n```" if c["cell_type"] == "code" else s)
    MD_OUT.write_text("\n\n".join(parts) + "\n", encoding="utf-8")

    n_code = sum(1 for c in out if c["cell_type"] == "code")
    n_md = len(out) - n_code
    print(f"完成：{len(out)} 个单元格（{n_md} 说明 + {n_code} 代码）")
    print(f"图表：{sum('plt.show()' in ''.join(c['source']) for c in out)} 张")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
