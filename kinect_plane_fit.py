"""Bounded, deterministic standard-library optical plane diagnostic.

This deliberately reports only a candidate surface; every authority flag is false.
"""
import math, random

MAX_POINTS, MIN_POINTS = 4096, 32
RESIDUAL_TOL = 0.025

def _base(valid=False):
    return {"plane_fit_valid": bool(valid), "normal_optical": None,
            "d": None, "inlier_count": 0, "total": 0, "inlier_ratio": 0.0,
            "rms_residual_m": None, "max_residual_m": None,
            "candidate_floor_compatible": False, "floor_qualified": False,
            "geometry_usable": False, "coverage_qualified": False,
            "localization_qualified": False, "navigation_valid": False,
            "motion_authorized": False}

def _finite_point(p):
    try:
        return isinstance(p, (list, tuple)) and len(p) == 3 and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            for v in p) and abs(p[0]) <= 20 and abs(p[1]) <= 20 and 0 < p[2] < 10
    except (OverflowError, ValueError, TypeError): return False

def _plane(a,b,c):
    ux,uy,uz = (b[i]-a[i] for i in range(3)); vx,vy,vz = (c[i]-a[i] for i in range(3))
    n=(uy*vz-uz*vy, uz*vx-ux*vz, ux*vy-uy*vx); q=math.sqrt(sum(x*x for x in n))
    if q < 1e-9: return None
    n=tuple(x/q for x in n); d=-sum(n[i]*a[i] for i in range(3))
    return n,d

def _resid(p,pl): return abs(sum(pl[0][i]*p[i] for i in range(3))+pl[1])

def _jacobi(c):
    a=[list(row) for row in c]; v=[[1.0 if i==j else 0.0 for j in range(3)] for i in range(3)]
    converged=False
    for _ in range(40):
        i,j=max(((i,j) for i in range(3) for j in range(i+1,3)), key=lambda ij:abs(a[ij[0]][ij[1]]))
        if abs(a[i][j]) < 1e-12: converged=True; break
        tau=(a[j][j]-a[i][i])/(2*a[i][j]); t=1/(abs(tau)+math.sqrt(1+tau*tau)); t=-t if tau<0 else t
        co=1/math.sqrt(1+t*t); s=t*co
        for k in range(3):
            if k not in (i,j):
                aik,ajk=a[i][k],a[j][k]; a[i][k]=a[k][i]=co*aik-s*ajk; a[j][k]=a[k][j]=s*aik+co*ajk
        aii,ajj,aij=a[i][i],a[j][j],a[i][j]
        a[i][i]=co*co*aii-2*s*co*aij+s*s*ajj; a[j][j]=s*s*aii+2*s*co*aij+co*co*ajj; a[i][j]=a[j][i]=0.0
        for k in range(3):
            vki,vkj=v[k][i],v[k][j]; v[k][i]=co*vki-s*vkj; v[k][j]=s*vki+co*vkj
    if not converged: return None
    order=sorted(range(3),key=lambda x:a[x][x]); vals=[a[x][x] for x in order]
    vecs=[tuple(v[i][x] for i in range(3)) for x in order]
    return vals,vecs

def _refit(ps):
    m=tuple(sum(p[i] for p in ps)/len(ps) for i in range(3)); c=[[0.0]*3 for _ in range(3)]
    for p in ps:
        q=[p[i]-m[i] for i in range(3)]
        for i in range(3):
            for j in range(3): c[i][j]+=q[i]*q[j]
    eig=_jacobi(c)
    if eig is None: return None
    vals,vecs=eig
    if vals[1] <= max(1e-8, vals[2]*1e-3): return None
    n=vecs[0]
    # Canonical sign: floor-like normals point optical +Y; otherwise first nonzero positive.
    if abs(n[1]) >= 0.55 and n[1] < 0: n=tuple(-x for x in n)
    elif abs(n[1]) < 0.55 and next((x for x in n if abs(x)>1e-10), 1) < 0: n=tuple(-x for x in n)
    d=-sum(n[i]*m[i] for i in range(3)); return n,d

def fit_optical_plane(points):
    out=_base(); out["total"] = len(points) if isinstance(points,(list,tuple)) else 0
    if not isinstance(points,(list,tuple)) or not MIN_POINTS <= len(points) <= MAX_POINTS or any(not _finite_point(p) for p in points): return out
    if len({tuple(p) for p in points}) < MIN_POINTS or len({tuple(p) for p in points}) != len(points): return out
    rng=random.Random(0x4B494E45); npts=len(points); candidates=[]
    for _ in range(96):
        a,b,c=rng.sample(range(npts),3); pl=_plane(points[a],points[b],points[c])
        if pl: candidates.append(pl)
    if not candidates: return out
    scored=sorted(((sum(_resid(p,pl)<=RESIDUAL_TOL for p in points),pl) for pl in candidates), reverse=True, key=lambda x:x[0])
    best_score,best=scored[0]
    ins=[p for p in points if _resid(p,best)<=RESIDUAL_TOL]
    need=max(12, int(math.ceil(npts*0.35)))
    if len(ins)<need: return out
    support_centre=tuple(sum(p[i] for p in ins)/len(ins) for i in range(3))
    # Collapse duplicate hypotheses, then reject any similarly supported
    # materially different plane (not merely the next duplicate sample).
    for alt_score,q in scored[1:]:
        if alt_score < best_score*0.95: break
        dot=abs(sum(best[0][i]*q[0][i] for i in range(3)))
        # Equal parallel surfaces are ambiguous too. Evaluate separation near
        # observed support, not at the optical origin where angle amplifies d.
        if dot < 0.995 or _resid(support_centre,q)>2*RESIDUAL_TOL: return out
    fit=_refit(ins)
    if fit is None: return out
    # Membership, not merely its count, must stabilize. Refuse bounded cycles
    # rather than claiming a least-squares fit over an unrelated final subset.
    for _ in range(8):
        final_ins=[p for p in points if _resid(p,fit)<=RESIDUAL_TOL]
        if final_ins == ins: break
        if len(final_ins) < need: return out
        ins=final_ins; fit=_refit(ins)
        if fit is None: return out
    else: return out
    residuals=[_resid(p,fit) for p in ins]; rms=math.sqrt(sum(x*x for x in residuals)/len(residuals)); mx=max(residuals)
    # Require meaningful 2-D support, avoiding collinear/slender clouds.
    spans=[max(p[i] for p in ins)-min(p[i] for p in ins) for i in range(3)]
    if sum(x*x for x in spans) < 1e-4 or sorted(spans)[1] < 0.03 or rms > RESIDUAL_TOL or mx > RESIDUAL_TOL: return out
    nn,d=fit; floor=nn[1] >= 0.55 and abs(nn[0]) <= 0.65 and abs(nn[2]) <= 0.65
    out.update(plane_fit_valid=True, normal_optical=list(nn), d=d, inlier_count=len(ins), inlier_ratio=len(ins)/npts,
               rms_residual_m=rms, max_residual_m=mx, candidate_floor_compatible=floor)
    return out
