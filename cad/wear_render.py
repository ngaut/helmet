"""把头盔 + 炮塔按一个头部姿态摆好、渲染成图（tools/render.py）。
用法：PYTHONPATH=. python3 wear_render.py 名字 低头° 转头° 侧弯° 面罩开度° 炮塔偏航° 炮塔俯仰° 视角 输出.png
（视角 = "yaw,pitch,距离,目标x,目标y,目标z"，弧度 / 毫米）"""
import os, sys, math, subprocess, numpy as np, trimesh, headform as HF, helmet as H
P=H.P; Y0,Z0=P['pivot']; OUTD='build/render'; os.makedirs(OUTD,exist_ok=True)
def pose_M(nod,turn,tilt):
    def f(X): 
        a=math.radians(turn); R=np.array([[math.cos(a),0,math.sin(a)],[0,1,0],[-math.sin(a),0,math.cos(a)]]); piv=np.array([0,0,-20.0]); X=(X-piv)@R.T+piv
        a=math.radians(tilt); R=np.array([[math.cos(a),-math.sin(a),0],[math.sin(a),math.cos(a),0],[0,0,1]]); piv=np.array([0,-105.0,-40.0]); X=(X-piv)@R.T+piv
        return HF.neck_move(X,nod)
    return f
C,hcg,_=np.load('parts/turret/frame.npy'); hc=(hcg-C)[1]
def trot(X,ps,th):
    t,s=math.radians(th),math.radians(ps); x,y,z=(X-C).T; y=y-hc
    y2=y*math.cos(t)+z*math.sin(t)+hc; z2=z*math.cos(t)-y*math.sin(t)
    return np.column_stack([x*math.cos(s)+z2*math.sin(s),y2,-x*math.sin(s)+z2*math.cos(s)])+C
L=lambda f: trimesh.load(f)
GROUPS={'light':['shell','pod_cover'],'dark':['chin_bar','bezel_l','bezel_r','bezel_rear','ear_cover_l','ear_cover_r','servo_door_l','servo_door_r','bay_cover_top_back_l','bay_cover_top_back_r','gear_cover_l','gear_cover_r','visor_gear_l','visor_gear_r'],
        'brow':['visor'],'shield':['visor_shield'],'orange':['servo_hub_l','servo_hub_r']}
TUR={'tlight':['base','stage'],'tdark':['head'],'tlens':['lens'],'tor':['ring','laser_ring'],'beam':['beam']}
COL={'light':'#6f757d:0.6','dark':'#101215:0.6','brow':'#101215:0.6','shield':'#050608:0.06:0.4:0.97','orange':'#ff5a10','tlight':'#9aa0a8:0.6','tdark':'#33373c:0.5','tlens':'#050608:0.05:0.6','tor':'#ff5a10','beam':'#ff2a2a:0.3:0:0.55','head':'#c99a7c:0.75','torso':'#c99a7c:0.85'}
def build(tag,nod,turn,tilt,va,tps,tth):
    f=pose_M(nod,turn,tilt); Rv=trimesh.transformations.rotation_matrix(-math.radians(va),[1,0,0],[0,Y0,Z0]); files=[]
    for g,names in list(GROUPS.items())+list(TUR.items())+[('head',['HEAD'])]:
        ms=[]
        for n in names:
            if g in TUR:
                m=L(f'parts/turret/{n}.stl')
                if n in ('stage','head','lens','laser_ring','beam'):
                    m=m.copy(); v=m.vertices
                    v=trot(v,tps,tth if n!='stage' else 0) if n!='stage' else trot(v,tps,0)
                    m.vertices=v
            elif n=='HEAD':
                tor=HF.torso_mesh(); cc=tor.triangles_center; jaw=(cc[:,1]>-100)&(cc[:,2]>10)
                m=trimesh.util.concatenate([L('head/head_preview.stl'),tor.submesh([np.where(jaw)[0]],append=True)])
            else:
                m=L(f'parts/{n}.stl')
                if n in ('visor','visor_shield','servo_hub_l','servo_hub_r'): m=m.copy(); m.apply_transform(Rv)
            m=m.copy(); m.vertices=f(np.asarray(m.vertices)); ms.append(m)
        out=f'{OUTD}/{tag}_{g}.stl'; trimesh.util.concatenate(ms).export(out); files.append(f'{out}:{COL[g]}')
    tor=HF.torso_mesh(); cc=tor.triangles_center; body=tor.submesh([np.where(~((cc[:,1]>-100)&(cc[:,2]>10)))[0]],append=True); body.export(f'{OUTD}/body.stl')
    return files+[f'{OUTD}/body.stl:{COL["torso"]}']
if __name__=='__main__':
    tag,nod,turn,tilt,va,tps,tth,views,png=sys.argv[1],*map(float,sys.argv[2:8]),sys.argv[8],sys.argv[9]
    files=build(tag,nod,turn,tilt,va,tps,tth)
    subprocess.run(['timeout','300','python3','tools/render.py',png]+files+[f'--views={views}','--size=640x560'],check=False,capture_output=True)
    print('ok',png)
