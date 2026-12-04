'''send one VESC terminal command (read-only, e.g. "faults") over USB and print the replies (COMM_PRINT)'''
import os, sys, time, termios, select
def crc16(b):
    c=0
    for x in b:
        c^=x<<8
        for _ in range(8): c=((c<<1)^0x1021)&0xFFFF if c&0x8000 else (c<<1)&0xFFFF
    return c
def pkt(payload):
    n=len(payload); c=crc16(payload)
    hdr=bytes([2,n]) if n<256 else bytes([3,n>>8,n&255])
    return hdr+payload+bytes([c>>8,c&255,3])
port=sys.argv[1]; cmd=sys.argv[2]
fd=os.open(port, os.O_RDWR|os.O_NOCTTY)
a=termios.tcgetattr(fd); a[0]=0; a[1]=0; a[3]=0; a[2]|=termios.CLOCAL|termios.CREAD; termios.tcsetattr(fd, termios.TCSANOW, a)
termios.tcflush(fd, termios.TCIOFLUSH)
os.write(fd, pkt(bytes([20])+cmd.encode()))   # COMM_TERMINAL_CMD = 20
buf=b''; t0=time.time(); out=[]
while time.time()-t0<3.0:
    r,_,_=select.select([fd],[],[],0.2)
    if r: buf+=os.read(fd,4096)
    while True:
        if len(buf)<3: break
        if buf[0]==2: n=buf[1]; h=2
        elif buf[0]==3:
            if len(buf)<4: break
            n=(buf[1]<<8)|buf[2]; h=3
        else: buf=buf[1:]; continue
        if len(buf)<h+n+3: break
        p=buf[h:h+n]; buf=buf[h+n+3:]
        if p and p[0]==21: out.append(p[1:].decode(errors='replace'))   # COMM_PRINT
os.close(fd)
print(''.join(out) if out else '(no reply)')
