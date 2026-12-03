import numpy as np, math, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
B,O,A,T,M,G="#257de0","#f47230","#00b894","#191919","#666666","#e6e6e6"
plt.rcParams.update({"font.size":10,"axes.edgecolor":M,"xtick.color":M,"ytick.color":M,"axes.labelcolor":T,
 "axes.spines.top":False,"axes.spines.right":False,"axes.grid":True,"grid.color":G})
def friis(st):
    F=None;Gl=1;cum=[]
    for n,g,nf in st:
        Fi=10**(nf/10); F=Fi if F is None else F+(Fi-1)/Gl; Gl*=10**(g/10); cum.append(10*math.log10(F))
    return cum
tail=[("Mixer",8,10),("IF filter",-6,6),("IF amp",38,5)]
opts={
 "A: SAW before LNA":[("T/R",-.6,.6),("SAW",-3,3),("LNA",16,1.2)]+tail,
 "B: LC pre-filter, LNA, then SAW (chosen)":[("T/R",-.6,.6),("LC BPF",-1,1),("LNA",16,1.2),("SAW",-3,3)]+tail,
 "C: no LNA":[("T/R",-.6,.6),("SAW",-3,3)]+tail,
}
fig,ax=plt.subplots(figsize=(8,3.6))
for (k,st),c,mk in zip(opts.items(),[O,B,M],["s","o","^"]):
    cum=friis(st); ax.plot(range(1,len(cum)+1),cum,marker=mk,color=c,lw=2,ms=7,label=k)
    ax.annotate(f"{cum[-1]:.1f} dB",(len(cum),cum[-1]),(6,0),textcoords="offset points",va="center",color=T,fontsize=9)
ax.set_xlabel("number of stages from the antenna"); ax.set_ylabel("cumulative NF [dB]")
ax.set_xlim(0.7,7.9); ax.legend(frameon=False,fontsize=9,loc="center right",bbox_to_anchor=(1,0.62))
ax.set_title("Receiver noise figure as stages are added (Friis)",loc="left",color=T,weight="bold")
fig.savefig("friis.png",dpi=200,bbox_inches="tight")
for k,st in opts.items(): print(k, [round(x,2) for x in friis(st)])

# LPF
eps2=10**(0.01)-1; fc=500e6; f=np.linspace(1e6,2e9,2000)
def att(n,x):
    x=np.asarray(x,float); T=np.where(x<=1,np.cos(n*np.arccos(np.clip(x,-1,1))),np.cosh(n*np.arccosh(np.maximum(x,1))))
    return 10*np.log10(1+eps2*T**2)
fig,ax=plt.subplots(figsize=(8,3.6))
ax.plot(f/1e6,-att(5,f/fc),color=O,lw=2,label="5th order")
ax.plot(f/1e6,-att(7,f/fc),color=B,lw=2,label="7th order (chosen)")
for h,lab in [(1,"f0 433.92"),(2,"2f0 868"),(3,"3f0 1302"),(4,"4f0 1736")]:
    ax.axvline(h*433.92,color=M,lw=0.8,ls=":"); ax.text(h*433.92+15,-95,lab,color=T,fontsize=8,rotation=90,va="bottom")
ax.axhline(-36,color=A,lw=1.5,ls="--"); ax.text(1990,-34,"needed ≈ 36 dB (+margin)",ha="right",color=T,fontsize=8)
ax.set_ylim(-100,5); ax.set_xlim(0,2000)
ax.set_xlabel("frequency [MHz]"); ax.set_ylabel("|S21| [dB]"); ax.legend(frameon=False,fontsize=9,loc="lower left")
ax.set_title("Harmonic low-pass filter: Chebyshev 0.1 dB ripple, fc = 500 MHz (ideal parts)",loc="left",color=T,weight="bold")
fig.savefig("lpf.png",dpi=200,bbox_inches="tight")

# link budget
d=np.logspace(-2,1,300)
fspl=20*np.log10(d)+20*np.log10(433.92)+32.44
pr=10+0+0-fspl
fig,ax=plt.subplots(figsize=(8,3.6))
ax.semilogx(d*1000,pr,color=B,lw=2,label="free space (Ptx +10 dBm, 0 dBi antennas)")
ax.semilogx(d*1000,pr-20,color=O,lw=2,label="with 20 dB extra loss (walls, ground)")
ax.axhline(-105,color=A,lw=1.5,ls="--"); ax.text(12,-103,"receiver sensitivity ≈ -105 dBm",color=T,fontsize=8)
ax.set_xlabel("distance [m]"); ax.set_ylabel("received power [dBm]"); ax.legend(frameon=False,fontsize=9,loc="upper right")
ax.set_title("Link budget at 433.92 MHz",loc="left",color=T,weight="bold")
fig.savefig("link.png",dpi=200,bbox_inches="tight")
