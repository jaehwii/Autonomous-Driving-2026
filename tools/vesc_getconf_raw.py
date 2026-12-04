import os, sys, time, termios, select
def crc16(b):
    c=0
    for x in b:
        c^=x<<8
        for _ in range(8): c=((c<<1)^0x1021)&0xffff if c&0x8000 else (c<<1)&0xffff
    return c
def pkt(p):
    h=bytes([2,len(p)]) if len(p)<256 else bytes([3,len(p)>>8,len(p)&255])
    return h+p+crc16(p).to_bytes(2,'big')+b'\x03'
fd=os.open('/dev/sensors/vesc',os.O_RDWR|os.O_NOCTTY)
a=termios.tcgetattr(fd);a[0]=0;a[1]=0;a[3]=0;a[2]|=termios.CLOCAL|termios.CREAD;termios.tcsetattr(fd,termios.TCSANOW,a);termios.tcflush(fd,termios.TCIOFLUSH)
def ask(cmd):
    os.write(fd,pkt(bytes([cmd]))); buf=b''; t=time.time()
    while time.time()-t<3:
        r,_,_=select.select([fd],[],[],0.2)
        if r: buf+=os.read(fd,8192)
        if len(buf)>3:
            if buf[0]==2: n=buf[1];o=2
            elif buf[0]==3: n=(buf[1]<<8)|buf[2];o=3
            else: buf=buf[1:];continue
            if len(buf)>=o+n+3: return buf[o:o+n]
    return None
for c,name in ((0,'fw'),(14,'mc'),(17,'app')):
    p=ask(c); open(f'/tmp/vesc_{name}.bin','wb').write(p or b''); print(name, len(p or b''), (p or b'')[:1])
