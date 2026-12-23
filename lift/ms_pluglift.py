"""usage: ms_pluglift.py <toolkit> <spu out dir> <plugin.pic:canon:image id:name> ...
Converts sound plugins (.pic files) once at a canonical address with --reloc, repeating until no jump leaves for an unknown spot,
and writes <out>/ms_plugs.c, which registers them by content."""
import os,re,struct,subprocess,sys
R=sys.argv[1]+'/tools'; sys.path.insert(0,R); from wrap_spu_elf import wrap
out=sys.argv[2]; decl=[]; reg=[]; data=[]
for a in sys.argv[3:]:
    f,canon,img,name=a.split(':'); b=open(f,'rb').read(); canon=int(canon,0); ph=struct.unpack('>I',b[28:32])[0]; k=struct.unpack('>H',b[44:46])[0]
    S=[struct.unpack('>8I',b[ph+32*i:ph+32*i+32]) for i in range(k)]; S=[x for x in S if x[0]==1]; print(name,'segments',[tuple(hex(v) for v in x) for x in S]); assert len(S)==1 or all(x[2]-x[1]==S[0][2]-S[0][1] for x in S)
    x=S[0]; code=b[x[1]:x[1]+x[4]]
    # entries: the ELF's own, and whatever follows a return or an unconditional jump (no-ops and padding skipped)
    w=struct.unpack('>%dI'%(len(code)//4),code[:len(code)//4*4]); seeds={canon+struct.unpack('>I',b[24:28])[0]-x[2],canon+0x10}   # the code starts after a 16-byte head
    for i,v in enumerate(w[:-1]):
        if v>>21==0x1A8 or v>>23==0x64:
            j=i+1
            while j<len(w) and w[j] in (0x00200000,0x4020007F,0): j+=1
            if j<len(w): seeds.add(canon+4*j)
        if v==0x330000CF: seeds.add(canon+4*(i-1)); d=f'{out}/{name}'; os.makedirs(d,exist_ok=True)
    n=len(code); elf=f'{out}/{name}.elf'
    for it in range(12):
        open(elf,'wb').write(wrap(code,base=canon,entry=min(seeds),symbols=[]))
        r=subprocess.run([sys.executable,R+'/spu_lifter.py',elf,'--auto-functions',elf,'--reloc','--merge-chunks','--return-entries','--extra-funcs',','.join(hex(x) for x in sorted(seeds)),'--symbol-prefix',name+'_','-o',d],capture_output=True,text=True)
        if r.returncode: print(r.stdout[-800:],r.stderr[-1500:]); sys.exit(1)
        h=open(d+'/spu_recomp.h').read(); ex={int(x,16) for x in re.findall(r'spu_func_([0-9A-Fa-f]{8})\(spu_context\* ctx\); /\* external',h)}
        new={x for x in ex if canon<=x<canon+n and x%4==0}-seeds
        if not new: break
        seeds|=new
    c=open(d+'/spu_recomp.c').read(); print(name,'bytes',n,'functions',len(re.findall(r'(?m)^void \w+spu_func_[0-9A-F]+\(spu_context\* ctx\) \{?',c)),'rounds',it+1,'outside',sorted(hex(x) for x in ex if not canon<=x<canon+n),'unsupported',len(re.findall(r'unsupported|\.word',c)))
    decl.append(f'extern void {name}_spu_recomp_register(void);'); data.append(f'static const uint8_t {name}_code[{n}] = {{'+','.join(str(x) for x in code)+'};')
    reg.append(f'    spu_begin_image({img}); {name}_spu_recomp_register(); spu_overlay_register_plug({name}_code, {n}u, 0x{canon:X}u, {img});')
open(out+'/ms_plugs.c','w').write('/* made by ms_pluglift.py */\n#include <stdint.h>\nextern void spu_begin_image(int image_id);\nextern void spu_overlay_register_plug(const uint8_t* code, uint32_t span, uint32_t canon, int image_id);\n'+'\n'.join(decl+data)+'\n__attribute__((constructor)) static void ms_plugs_ctor(void)\n{\n'+'\n'.join(reg)+'\n    spu_begin_image(0);\n}\n')
