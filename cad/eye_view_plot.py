"""画双眼视野图（读 build/eye_view.json，写 build/eye_view.png）。"""
import json,math,numpy as np,matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
from matplotlib import font_manager as fm
fp='/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'; fm.fontManager.addfont(fp); plt.rcParams['font.family']=fm.FontProperties(fname=fp).get_name()
d=json.load(open('build/eye_view.json')); AZ=np.array(d['az']); EL=np.array(d['el'])
def normal(a,e): return (a/(100 if a>=0 else 60))**2+(e/(55 if e>=0 else 70))**2<=1
H=np.arange(-110,111,1.0); V=np.arange(-80,71,1.0)
fig,axs=plt.subplots(1,2,figsize=(12,5.2),dpi=150)
for ax,st in zip(axs,('合上','全开')):
    img=np.full((len(V),len(H),3),1.0)
    for i,e in enumerate(V):
        for j,h in enumerate(H):
            best=None
            for eye,s in (('左眼',-1),('右眼',1)):
                a=s*h               # 这只眼的“往外”角
                if not normal(a,e): continue
                ii=int(np.argmin(abs(EL-e))); jj=int(np.argmin(abs(AZ-a)))
                c=d['res'][st][eye][ii][jj]
                rank={0:0,3:1,2:2}[c]
                best=rank if best is None else min(best,rank)
            if best is None: continue
            img[i,j]=[(0.86,0.90,0.80),(0.62,0.78,0.92),(0.25,0.25,0.30)][best]
    ax.imshow(img,origin='lower',extent=[H[0],H[-1],V[0],V[-1]],aspect='equal')
    ax.plot([-105,105,105,-105,-105],[-45,-45,7,7,-45],ls='--',lw=1.2,c='#d97706')
    ax.set_title('面罩'+st+('（透明片落下）' if st=='合上' else f'（翻到头顶）'),fontsize=12)
    ax.set_xlabel('左 ← 水平角（°）→ 右'); ax.set_ylabel('下 ← 仰角（°）→ 上'); ax.set_xlim(-110,110); ax.set_ylim(-80,70)
    ax.axhline(0,c='k',lw=.4,alpha=.3); ax.axvline(0,c='k',lw=.4,alpha=.3)
from matplotlib.patches import Patch
from matplotlib.lines import Line2D
fig.legend(handles=[Patch(color=(0.86,0.90,0.80),label='直接看得见（不隔东西）'),Patch(color=(0.62,0.78,0.92),label='透过透明面罩片看得见'),Patch(color=(0.25,0.25,0.30),label='被头盔挡住'),Patch(facecolor='white',edgecolor='#999',label='人眼本来就看不到'),Line2D([],[],ls='--',c='#d97706',label='头盔标准最低要求（ECE 22.06：左右 105°，上 7°，下 45°）')],loc='lower center',ncol=3,fontsize=9,frameon=False)
plt.tight_layout(rect=[0,0.15,1,0.95]); plt.savefig('build/eye_view.png',facecolor='white')
