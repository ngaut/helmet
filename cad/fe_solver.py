"""体素有限元求解器（1 mm 八节点六面体、E 取受力件材料的层间模量（PAHT-CF 2180 MPa，偏保守）、ν = 0.39）：fe_visor.py、fe_chin.py、fe_panels.py 共用。
求解：有 pypardiso 就用直接法（分解一次，所有工况回代），没有就用 pyamg（6 个刚体运动做近零空间）+ 共轭梯度；不收敛直接报错。
依赖：pip install pypardiso pyamg scipy matplotlib manifold3d"""
import math, os, time, numpy as np, scipy.sparse as sp, pyamg
from matplotlib.path import Path
import helmet as _H
E = _H.STRUCT['E_z']; nu = 0.39          # 应力和 E 无关（力加载、单一材料），只有变形跟着 E 变


def voxelize(m, h):
    bb=m.bounding_box(); x0,y0,z0,x1,y1,z1=bb
    xs=np.arange(x0+h/2,x1,h); ys=np.arange(y0+h/2,y1,h); zs=np.arange(z0+h/2,z1,h)
    X,Y=np.meshgrid(xs,ys,indexing='ij'); pts=np.column_stack([X.ravel(),Y.ravel()])
    occ=np.zeros((len(xs),len(ys),len(zs)),bool)
    for k,z in enumerate(zs):
        cs=m.slice(z)
        polys=cs.to_polygons()
        if not polys: continue
        inside=np.zeros(len(pts),int)
        for poly in polys:
            inside+=Path(np.asarray(poly)).contains_points(pts).astype(int)
        occ[:,:,k]=(inside%2==1).reshape(len(xs),len(ys))
    return occ,(xs,ys,zs)

def KE(h):
    # 8 节点六面体，2×2×2 高斯积分
    D=E/((1+nu)*(1-2*nu))*np.array([[1-nu,nu,nu,0,0,0],[nu,1-nu,nu,0,0,0],[nu,nu,1-nu,0,0,0],[0,0,0,(1-2*nu)/2,0,0],[0,0,0,0,(1-2*nu)/2,0],[0,0,0,0,0,(1-2*nu)/2]])
    nd=np.array([[-1,-1,-1],[1,-1,-1],[1,1,-1],[-1,1,-1],[-1,-1,1],[1,-1,1],[1,1,1],[-1,1,1]],float)
    g=1/math.sqrt(3); K=np.zeros((24,24))
    def Bm(xi,et,ze):
        dN=np.array([[0.125*nd[i,0]*(1+nd[i,1]*et)*(1+nd[i,2]*ze),0.125*nd[i,1]*(1+nd[i,0]*xi)*(1+nd[i,2]*ze),0.125*nd[i,2]*(1+nd[i,0]*xi)*(1+nd[i,1]*et)] for i in range(8)])*(2/h)
        B=np.zeros((6,24))
        for i in range(8):
            dx,dy,dz=dN[i]
            B[0,3*i]=dx;B[1,3*i+1]=dy;B[2,3*i+2]=dz
            B[3,3*i]=dy;B[3,3*i+1]=dx;B[4,3*i+1]=dz;B[4,3*i+2]=dy;B[5,3*i]=dz;B[5,3*i+2]=dx
        return B
    for xi in(-g,g):
        for et in(-g,g):
            for ze in(-g,g):
                B=Bm(xi,et,ze); K+=B.T@D@B*(h/2)**3
    return K,D,Bm(0,0,0),nd

def _keep_supported(occ,grid,h,fix_fn):
    """只留跟固定点面相连（6 邻接）的体素块：只靠一个角点 / 一条棱挨着的体素、和孤立的小块在刚度矩阵里是奇异的
    （能绕那个点 / 那条棱转），直接法会报错、迭代法不收敛。它们传不了力，去掉不影响结果。"""
    from scipy import ndimage
    xs,ys,zs=grid
    lab,nl=ndimage.label(occ)
    if nl<=1: return occ
    keep=np.zeros(nl+1,bool)
    ei=np.argwhere(occ); l=lab[occ]
    for c in np.array(np.meshgrid([-.5,.5],[-.5,.5],[-.5,.5])).T.reshape(-1,3):     # 每个体素的 8 个角点
        p_=np.column_stack([xs[ei[:,0]]+c[0]*h,ys[ei[:,1]]+c[1]*h,zs[ei[:,2]]+c[2]*h])
        keep[np.unique(l[fix_fn(p_)])]=True
    drop=occ&~keep[lab]
    if drop.any(): print(f'  去掉没和固定点面相连的体素 {int(drop.sum())} 个（{int((~keep[1:]).sum())} 块）',flush=True)
    return occ&keep[lab]

def solve(occ,grid,h,fix_fn,loads):
    occ=_keep_supported(occ,grid,h,fix_fn)
    xs,ys,zs=grid; nx,ny,nz=occ.shape
    ei=np.argwhere(occ)                                   # element index (i,j,k)
    nd=np.array([[0,0,0],[1,0,0],[1,1,0],[0,1,0],[0,0,1],[1,0,1],[1,1,1],[0,1,1]])
    nid=lambda i,j,k:(i*(ny+1)+j)*(nz+1)+k
    en=np.stack([nid(ei[:,0]+a,ei[:,1]+b,ei[:,2]+c) for a,b,c in nd],1)
    used,inv=np.unique(en,return_inverse=True); en=inv.reshape(en.shape)
    nn=len(used)
    ui=used//((ny+1)*(nz+1)); uj=(used//(nz+1))%(ny+1); uk=used%(nz+1)
    npos=np.column_stack([xs[0]-h/2+ui*h, ys[0]-h/2+uj*h, zs[0]-h/2+uk*h])
    Ke,D,B0,_=KE(h)
    edof=(3*en[:,:,None]+np.arange(3)).reshape(len(en),24)
    fixed=fix_fn(npos)
    fd=np.concatenate([3*np.where(fixed)[0]+a for a in range(3)])
    free=np.setdiff1d(np.arange(3*nn),fd); nf=len(free)
    fmap=np.full(3*nn,-1,np.int64); fmap[free]=np.arange(nf)
    # 只装配自由自由度的上三角（直接法只要它；省掉整个 K 和切片的拷贝，护杠模型从 6 GB 以上降到能放进 8 GB）
    Kd=sp.csr_matrix((nf,nf))
    for s in range(0,len(edof),20000):
        e=fmap[edof[s:s+20000]]
        I=np.repeat(e,24,1).ravel(); J=np.tile(e,(1,24)).ravel(); V=np.tile(Ke.ravel(),len(e))
        m=(I>=0)&(J>=0)&(I<=J)
        Kd=Kd+sp.csr_matrix((V[m],(I[m],J[m])),shape=(nf,nf))
        del I,J,V,m
    dg=Kd.diagonal()
    Kmul=lambda x: Kd@x+Kd.T@x-dg*x                             # 整个对称矩阵乘向量
    try:
        import pypardiso                                     # 直接法（Intel MKL PARDISO）：Cholesky 分解一次，每个工况只回代（< 1 s）
    except ImportError:
        pypardiso=None
    ps=None
    if pypardiso is not None and not os.environ.get('FE_AMG'):
        # 先做符号分析，PARDISO 报出分解要多少内存；放不下（面罩 51 万自由度要 1.6 GB，平面板模型在 8 GB 机器上放不下）就改用迭代法
        ps=pypardiso.PyPardisoSolver(); ps.set_matrix_type(2)          # 实对称正定
        ps.size_limit_storage=0                                        # 不留矩阵副本，只记哈希
        ps._check_A(Kd); ps.set_phase(11); ps._call_pardiso(Kd,np.zeros((nf,1)))
        need=max(int(ps.iparm[14]),int(ps.iparm[15])+int(ps.iparm[16]))*1024        # iparm 是 int32：先转 Python int 再乘，不然溢出成负数
        avail=next(int(l.split()[1])*1024 for l in open('/proc/meminfo') if l.startswith('MemAvailable')) if os.path.exists('/proc/meminfo') else 1<<60
        if need>0.8*avail:
            print(f'  直接法要 {need/2**30:.1f} GB，可用 {avail/2**30:.1f} GB：改用迭代法',flush=True)
            ps.free_memory(everything=True); ps=None
    if ps is not None:
        ps.set_phase(22); ps._call_pardiso(Kd,np.zeros((nf,1)))      # 数值分解一次
        ps.factorized_A=ps._hash_csr_matrix(Kd)                        # 之后 solve 只回代（phase 33）
        class _Direct:
            def solve(self,b,residuals=None,**_):
                x=ps.solve(Kd,b)
                if residuals is not None: residuals.extend([np.linalg.norm(b),np.linalg.norm(Kmul(x)-b)])
                return x
        ml=_Direct()
    else:
        # 没有 PARDISO（比如 Apple 芯片）就用代数多重网格 + 共轭梯度。
        # 以前只给常数向量，CG 跑满 400 次也不收敛（面罩模型相对残差 5，应力算低了一半）。
        # 弹性问题的近零空间是 6 个刚体运动（3 个平移 + 3 个转动）：交给 AMG 才收敛得快（只给常数向量时 CG 常常跑满 maxiter）。
        # 固定是整节点固定，自由自由度按节点成组，矩阵按 3×3 块（BSR）存。
        p_=npos-npos.mean(0); nb=np.zeros((3*nn,6))
        nb[0::3,0]=1; nb[1::3,1]=1; nb[2::3,2]=1
        nb[0::3,3]=-p_[:,1]; nb[1::3,3]=p_[:,0]
        nb[1::3,4]=-p_[:,2]; nb[2::3,4]=p_[:,1]
        nb[0::3,5]=p_[:,2]; nb[2::3,5]=-p_[:,0]
        Kf=(Kd+Kd.T-sp.diags(dg)).tobsr(blocksize=(3,3))
        ml=pyamg.smoothed_aggregation_solver(Kf,B=nb[free],BH=nb[free].copy(),symmetry='hermitian',strength=('symmetric',{'theta':0.0}),
                                             smooth='jacobi',max_coarse=1000)
    res={}
    ecent=np.column_stack([xs[ei[:,0]],ys[ei[:,1]],zs[ei[:,2]]])
    for name,lf in loads.items():
        F=np.zeros(3*nn); lf(npos,F)
        u=np.zeros(3*nn)
        rs=[]
        x=ml.solve(F[free],tol=1e-7,accel='cg',maxiter=400,residuals=rs)
        rel=rs[-1]/max(rs[0],1e-30)
        assert rel<1e-5, f'{name}: 没有收敛（相对残差 {rel:.1e}）'      # 不收敛的结果不能拿来过关卡
        u[free]=x
        ue=u[edof]
        sig=(D@B0@ue.T).T
        vm=np.sqrt(0.5*((sig[:,0]-sig[:,1])**2+(sig[:,1]-sig[:,2])**2+(sig[:,2]-sig[:,0])**2)+3*(sig[:,3]**2+sig[:,4]**2+sig[:,5]**2))
        res[name]=(vm,u,npos)
    return res,ecent,fixed,npos


