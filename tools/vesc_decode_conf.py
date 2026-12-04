import re, struct, math, sys
exec(open(__file__.replace('vesc_decode_conf','vesc_decode_lib')).read().split('xml=open')[0])
xml=open(sys.argv[1]).read()
fields=re.findall(r'<([A-Za-z0-9_]+)>([^<]*)</\1>', xml)
fields=[(k,v) for k,v in fields if k not in ('ConfigVersion','Signature')]
blob=open(sys.argv[2],'rb').read()[1:]
N=len(blob)
def opts(p,r):
    o=[]
    if p+4<=N:
        o.append(('f32',f32auto(blob[p:p+4]),4)); o.append(('i32',struct.unpack('>i',blob[p:p+4])[0],4)); o.append(('u32',struct.unpack('>I',blob[p:p+4])[0],4))
    if p+2<=N:
        for sc in (1,10,100,1000,10000,1e5):
            o.append((f'i16/{sc}',struct.unpack('>h',blob[p:p+2])[0]/sc,2)); o.append((f'u16/{sc}',struct.unpack('>H',blob[p:p+2])[0]/sc,2))
    if p+1<=N: o.append(('u8',blob[p],1)); o.append(('i8',struct.unpack('>b',blob[p:p+1])[0],1))
    return o
def match(x,r):
    if r is None: return False
    return (r==0 and x==0) or (r!=0 and abs(x-r)<=abs(r)*2e-3+1e-12)
INF=10**9
import functools, sys as _s
_s.setrecursionlimit(10000)
@functools.lru_cache(None)
def best(i,p):
    if i==len(fields): return (0 if p<=N else INF, None)
    if p>=N: return (INF,None)
    k,v=fields[i]
    try: r=float(v)
    except: r=None
    bc=(INF,None)
    seen=set()
    for t,x,n in opts(p,r):
        m=match(x,r)
        if not m and n in seen: continue
        if not m: seen.add(n)
        c=(0 if m else 1)+best(i+1,p+n)[0]
        if c<bc[0]: bc=(c,(t,x,n,m))
    return bc
p=4; i=0; tot=best(0,4)[0]; print('mismatches',tot)
while i<len(fields):
    c,(t,x,n,m)=best(i,p); k,v=fields[i]
    if not m or k in sys.argv[3:]: print(f"{k:30s} ref={v:>12s} now={x:.6g} ({t}){'' if m else '  <-- CHANGED'}")
    p+=n; i+=1
print('end',p,N)
