import re, struct, math, sys
def f32auto(b):
    res=struct.unpack('>I',b)[0]
    e=(res>>23)&0xff; sig=res&0x7fffff; neg=res>>31
    if e==0 and sig==0: return 0.0
    v=math.ldexp(sig/(8388608.0)/2.0+0.5, e-126)  # firmware: ldexp((sig/8388608)/2+0.5, e-126)
    return -v if neg else v
xml=open(sys.argv[1]).read()
body=xml.split('<MCConfiguration>')[1] if '<MCConfiguration>' in xml else xml
fields=re.findall(r'<([A-Za-z0-9_]+)>([^<]*)</\1>', body)
fields=[(k,v) for k,v in fields if k not in ('ConfigVersion','Signature')]
blob=open(sys.argv[2],'rb').read()[1:]
pos=4  # signature
out=[]
def cands(p):
    c=[]
    if p+4<=len(blob):
        c.append(('f32',f32auto(blob[p:p+4]),4))
        c.append(('i32',struct.unpack('>i',blob[p:p+4])[0],4))
    if p+2<=len(blob):
        c.append(('i16',struct.unpack('>h',blob[p:p+2])[0],2))
        c.append(('u16',struct.unpack('>H',blob[p:p+2])[0],2))
    if p+1<=len(blob): c.append(('u8',blob[p],1))
    return c
def num(v):
    try: return float(v)
    except: return None
for k,v in fields:
    r=num(v); best=None
    for t,val,n in cands(pos):
        if r is None: continue
        for sc in ([1] if t in('f32','u8','i32') else [1,10,100,1000,10000,1e5]):
            x=val/sc
            if (r==0 and x==0) or (r!=0 and abs(x-r)<=abs(r)*2e-3+1e-9):
                best=(t,x,n); break
        if best: break
    if best is None:
        # guess: float32 if reference is non-integer-ish, else u8
        if r is not None and (r!=int(r) or abs(r)>255): t,val,n=cands(pos)[0]
        else: t,val,n=('u8',blob[pos],1)
        best=(t,val,n); out.append((k,v,best[1],'CHANGED?'))
    pos+=best[2]
    if not out or out[-1][0]!=k: out.append((k,v,best[1],''))
print('consumed',pos,'of',len(blob))
for k,v,x,f in out:
    if f or k in sys.argv[3:]: print(f"{k:32s} ref={v:>14s} now={x} {f}")
