import json, math, pickle, pathlib, ast
from PIL import Image, ImageDraw, ImageFont

HERE=pathlib.Path(__file__).resolve().parent
ROOT=HERE.parents[1]
RUN=ROOT/'experiments/litereality-agent-poc/runs/issue-30-custom-kitchen/output/input'
SCAN=ROOT/'backend/testdata'
DATA=RUN/'scene_init/obj_stage/object_init/input/scene_data/input'
room=json.load(open(SCAN/'room.json',encoding='utf-8'))
base=json.load(open(DATA/'layout_baseline.json',encoding='utf-8'))['shell']
layout=json.load(open(DATA/'layout_shell.json',encoding='utf-8'))
seed=json.load(open(RUN/'scene_init/scene_stage/room_init/room_preview/room_layout.json',encoding='utf-8'))
final=json.load(open(RUN/'realism_authoring/room_preview/room_layout.json',encoding='utf-8'))
extracted=pickle.load(open(DATA/'objects.extracted.pkl','rb'))
repaired=pickle.load(open(DATA/'objects.pkl','rb'))

def xy_arkit(p): return (float(p[0]),-float(p[2]))
def center_from_obj(o): return xy_arkit(o['position'])
def get_layout_objects(d): return {o['id']:o for o in d['objects']}
seed_obj=get_layout_objects(seed); final_obj=get_layout_objects(final)
ex={o['object_type']:o for o in extracted}; rp={o['object_type']:o for o in repaired}
# Read editable SHELL snapshots from the exact recipes.
def read_shell(path):
 tree=ast.parse(path.read_text(encoding='utf-8'))
 for n in tree.body:
  if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='SHELL' for t in n.targets): return ast.literal_eval(n.value)
 return {}
seed_shell=read_shell(RUN/'scene_init/scene_stage/room_init/room/Room.py')
final_shell=read_shell(RUN/'realism_authoring/room/Room.py')

# Output measurement evidence used in the report.
items=[]
for name in ['Table0','Table1','Storage0','Storage1','Refrigerator0','Chair0','Chair1']:
 o,l=ex[name],rp[name]; p0=center_from_obj(o); p1=xy_arkit(l['position'])
 seed_center=seed_obj.get(name,{}).get('center',None)
 final_center=final_shell.get('objects',{}).get(name,{}).get('center')
 item={'id':name,'source_xy_m':p0,'layout_xy_m':p1,'layout_shift_m':math.dist(p0,p1),'source_dims':list(map(float,o['bbox'])),'layout_dims':list(map(float,l['bbox'])),'yaw_source_deg':float(o['rotation']),'yaw_layout_deg':float(l['rotation']),'seed_center_xy_m':seed_center[:2] if seed_center else None,'final_center_xy_m':final_center[:2] if final_center else None}
 if seed_center: item['seed_shift_m']=math.dist(p0,seed_center[:2])
 if final_center: item['final_shift_m']=math.dist(p0,final_center[:2])
 items.append(item)
for name,uuid in [('Door0','2A1094D7-57BF-4904-872A-3AC1272E2A78'),('Door1','22483471-26C9-45E9-9887-A84E6043A455')]:
 o=next(x for x in room['doors'] if x['identifier']==uuid); p=xy_arkit(o['transform'][12:15]); s=seed_obj[name]['center']; f=final_obj[name]['center']
 items.append({'id':name,'roomplan_uuid':uuid,'parent_wall_uuid':o['parentIdentifier'],'source_xy_m':p,'seed_xy_m':s[:2],'final_xy_m':f[:2],'seed_shift_m':math.dist(p,s[:2]),'final_shift_m':math.dist(p,f[:2]),'author_shift_m':math.dist(s[:2],f[:2]),'source_dims_m':list(map(float,o['dimensions'])),'seed_world_bbox_m':seed_obj[name]['size'],'final_world_bbox_m':final_obj[name]['size']})
(HERE/'measurements.json').write_text(json.dumps({'coordinate_note':'ARKit (x,y,z) -> Blender (x,-z,y); x/y positions are horizontal Blender plan coordinates.','items':items},indent=2),encoding='utf-8')

# Coordinate overlay; source shell uses baseline walls, final authored shell uses saved recipe.
W,H=1500,1120; scale=150; xmin,xmax=-4.15,3.8; ymin,ymax=-3.1,2.9
margin=110
im=Image.new('RGB',(W,H),'white'); d=ImageDraw.Draw(im)
try: font=ImageFont.truetype('arial.ttf',18); small=ImageFont.truetype('arial.ttf',14); title=ImageFont.truetype('arial.ttf',25)
except: font=small=title=ImageFont.load_default()
def pt(xy): return (int(margin+(xy[0]-xmin)*scale),int(H-85-(xy[1]-ymin)*scale))
def line(a,b,fill,width=2): d.line([pt(a),pt(b)],fill=fill,width=width)
# meter grid
for x in range(math.ceil(xmin),math.floor(xmax)+1):
 line((x,ymin),(x,ymax),(230,230,230),1); d.text(pt((x,ymin)),str(x),fill=(100,100,100),font=small)
for y in range(math.ceil(ymin),math.floor(ymax)+1):
 line((xmin,y),(xmax,y),(230,230,230),1); d.text(pt((xmin,y)),str(y),fill=(100,100,100),font=small)
# RoomPlan baseline shell and authored walls
for name,w in base['walls'].items(): line(w['start'],w['end'],(95,105,115),3)
for name,w in final_shell.get('walls',{}).items():
 a,b=pt(w['start']),pt(w['end']); d.line([a,b],fill=(205,145,45),width=2)
# object positions
colors={'original':(35,110,190),'layout':(55,160,100),'seed':(150,90,175),'current':(205,55,55)}
highlight=['Table1','Storage0','Door0','Door1']
for name,o in ex.items():
 p0=center_from_obj(o); x,y=pt(p0); rad=8 if name in highlight else 4; d.ellipse((x-rad,y-rad,x+rad,y+rad),fill=colors['original'],outline='white')
 if name in highlight:d.text((x+10,y-23),f'{name} source',fill=colors['original'],font=small)
for name,o in rp.items():
 p0=center_from_obj(o); p1=xy_arkit(o['position']); x,y=pt(p1); d.ellipse((x-6,y-6,x+6,y+6),fill=colors['layout'])
for name in ['Table0','Table1','Storage0','Storage1','Refrigerator0','Chair0','Chair1']:
 if name not in final_shell.get('objects',{}):continue
 p0=center_from_obj(ex[name]); p1=final_shell['objects'][name]['center'][:2]; line(p0,p1,(215,85,80),2)
 x,y=pt(p1); d.rectangle((x-6,y-6,x+6,y+6),fill=colors['current'])
 if name in highlight:d.text((x+9,y+8),f'{name} current',fill=colors['current'],font=small)
for name,uuid in [('Door0','2A1094D7-57BF-4904-872A-3AC1272E2A78'),('Door1','22483471-26C9-45E9-9887-A84E6043A455')]:
 o=next(x for x in room['doors'] if x['identifier']==uuid); src=xy_arkit(o['transform'][12:15]); s=seed_obj[name]['center'][:2]; f=final_obj[name]['center'][:2]
 line(src,f,(190,35,35),2)
 for p,c in [(src,colors['original']),(s,colors['seed']),(f,colors['current'])]:
  x,y=pt(p);d.ellipse((x-7,y-7,x+7,y+7),fill=c,outline='white')
 d.text((pt(f)[0]+10,pt(f)[1]+7),name+' current',fill=colors['current'],font=small)
# labels, title, legend
d.text((margin,22),'Issue #30 — source, layout, seed and authored room positions',font=title,fill=(20,20,20))
d.text((margin,54),'Top-down, Blender XY meters; red arrows join RoomPlan source to current authored positions. Gray = source walls; ochre = authored walls.',font=small,fill=(45,45,45))
legend=[('RoomPlan source',(35,110,190)),('layout repair',(55,160,100)),('seed build',(150,90,175)),('current recipe',(205,55,55)),('author-edited walls',(205,145,45))]
for i,(label,c) in enumerate(legend):
 xx=margin+i*250; yy=H-35; d.ellipse((xx,yy-7,xx+14,yy+7),fill=c);d.text((xx+20,yy-12),label,font=small,fill=(30,30,30))
im.save(HERE/'spatial_overlay.png')
print('wrote',HERE/'measurements.json')
print('wrote',HERE/'spatial_overlay.png')
for x in items: print(x['id'], 'layout',x.get('layout_shift_m'), 'seed',x.get('seed_shift_m'), 'final',x.get('final_shift_m'))
