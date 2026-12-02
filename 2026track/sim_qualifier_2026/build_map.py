#!/usr/bin/env python3
"""Build a tentative F1TENTH map from annotated, rectified track photographs."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw
from scipy.interpolate import CubicSpline
from scipy.ndimage import label
from shapely.geometry import LineString, Polygon


OUT = Path(__file__).resolve().parent
PHOTO = OUT.parent / 'KakaoTalk_20261201_205759374.jpg'
DEFAULT_REPO = Path('/home/daehyeok/projects/Autonomous-Driving-2026-codex-training')

# Annotations in the 410 x 1170 rectified image, x right and y down.
# The enclosed center has incomplete scan coverage. The cross barriers seen in
# the photographs bound it, so its interior is treated as off course.
OUTER = [(50,63),(105,54),(205,54),(315,63),(375,74),(389,102),
         (392,170),(396,350),(393,540),(385,760),(376,980),(365,1105),
         (346,1124),(267,1122),(245,1111),(214,1113),(148,1112),
         (88,1119),(49,1110),(31,1076),(24,1013),(23,911),(24,812),
         (29,693),(46,627),(91,609),(100,579),(94,534),(49,450),
         (45,390),(46,325),(43,260),(30,195),(30,111)]
ISLAND = [(113,158),(142,214),(151,271),(147,304),(163,347),(167,405),
          (188,449),(313,447),(326,220),(319,161),(332,205),(330,302),
          (320,463),(315,615),(307,753),(302,841),(304,887),(305,1009),
          (297,1024),(286,1004),(284,897),(271,877),(148,875),(134,887),
          (125,1002),(115,1022),(106,1006),(114,932),(115,875),(119,835),
          (122,772),(143,719),(177,667),(195,613),(203,549),(195,495),
          (172,447),(157,406),(155,348),(139,307),(137,264),(137,215)]
TOP_SPUR = [(191,54),(190,100),(191,145),(203,164),(233,176),
            (250,202),(257,242),(253,288),(246,321),(224,313)]
BOTTOM_SPUR = [(153,1135),(177,1090),(193,1034),(195,993),(204,968),
               (219,978),(230,1013),(231,1055),(244,1103),(262,1140)]

# Route order follows the wall topology. These are initialization points for
# fitting a track reference, with no implication of the official start line.
GUIDE = [(354,675),(356,500),(358,325),(357,204),(352,135),(335,111),
         (299,103),(260,108),(234,123),(235,145),(268,167),(284,195),
         (288,250),(286,321),(278,368),(254,390),(222,390),(201,370),
         (190,326),(182,280),(182,224),(174,177),(160,132),(136,107),
         (98,106),(71,133),(68,187),(81,250),(88,319),(92,403),
         (111,474),(132,525),(141,581),(129,639),(99,691),(77,746),
         (69,815),(68,899),(65,968),(66,1023),(80,1062),(106,1075),
         (137,1057),(151,1017),(163,963),(181,932),(205,918),(231,930),
         (247,957),(253,1006),(265,1050),(293,1074),(323,1069),
         (340,1039),(343,978),(347,872),(351,763)]


def rectified_photo():
    destination = [(35,35),(375,35),(375,1135),(35,1135)]
    photo_anchors = [(575,117),(807,183),(290,730),(14,548)]
    matrix = []
    values = []
    for (u,v),(x,y) in zip(destination,photo_anchors):
        matrix.extend([[u,v,1,0,0,0,-x*u,-x*v],[0,0,0,u,v,1,-y*u,-y*v]])
        values.extend([x,y])
    transform = np.linalg.solve(matrix,values)
    with Image.open(PHOTO) as image:
        return image.transform((410,1170),Image.Transform.PERSPECTIVE,transform,Image.Resampling.BICUBIC)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,default=DEFAULT_REPO)
    parser.add_argument('--meters-per-pixel',type=float,default=.022,
                        help='Assumed scale of the rectified view. Replace with surveyed calibration when available.')
    args=parser.parse_args()
    if args.meters_per_pixel<=0:
        parser.error('meters-per-pixel must be positive')
    repo=args.repo.resolve()
    sys.path[:0]=[str(repo/'tools'),str(repo/'src/f1tenth')]
    from compare_reference_limits_1126 import footprint_screen
    from map_to_track import cast, normals, save
    from utils.raceline import min_curvature_line, resample_closed

    scale=args.meters_per_pixel
    def metric(points):
        return (np.asarray(points,dtype=float)-[15,1135])*[scale,-scale]

    floor=Polygon(metric(OUTER)).buffer(-.19,join_style=1)
    # Round rasterized joins and fix any pinched contacts in the traced island.
    island=Polygon(metric(ISLAND)).buffer(0).buffer(.15,join_style=1)
    floor=floor.difference(island)
    for spur in (TOP_SPUR,BOTTOM_SPUR):
        floor=floor.difference(LineString(metric(spur)).buffer(.23))
    if floor.geom_type=='MultiPolygon':
        ordered=sorted(floor.geoms,key=lambda part:part.area,reverse=True)
        # The U-shaped bottom barrier encloses a small off-course pocket.
        if sum(part.area for part in ordered[1:])>2.0*(scale/.022)**2:
            raise ValueError('Unexpected disconnected region in the reconstruction')
        floor=ordered[0]
    if floor.geom_type!='Polygon' or len(floor.interiors)!=1:
        raise ValueError('The reconstruction must produce one connected single loop')

    resolution=.04
    low=np.floor((np.asarray(floor.bounds[:2])-.4)/resolution)*resolution
    high=np.ceil((np.asarray(floor.bounds[2:])+.4)/resolution)*resolution
    width,height=np.ceil((high-low)/resolution).astype(int)
    image=Image.new('L',(int(width),int(height)));draw=ImageDraw.Draw(image)
    def pixels(ring):
        return [tuple(p) for p in ((np.asarray(ring.coords)-low)/resolution-.5)]
    draw.polygon(pixels(floor.exterior),fill=255)
    for hole in floor.interiors:
        draw.polygon(pixels(hole),fill=0)
    occupancy=np.asarray(image).copy();free=occupancy>128
    if label(free)[1]!=1:
        raise ValueError('Rasterized route is disconnected')

    guide=metric(GUIDE)
    center,_=resample_closed(guide,.1)
    def widths(line):
        normal=normals(line)
        return cast(free,resolution,low,line,normal,5.),cast(free,resolution,low,line,-normal,5.)
    left,right=widths(center)
    arrays={'occupancy':occupancy,'resolution':resolution,'origin':np.r_[low,0.]}
    test_lines=[('annotated spline',center)]
    coarse,_=resample_closed(center,.25)
    wl,wr=widths(coarse)
    for margin in (.50,.44,.38):
        line,_=min_curvature_line(coarse,wl,wr,margin)
        test_lines.append((f'minimum curvature, {margin:g} m center allowance',resample_closed(line,.1)[0]))
    ranked=[];screens=[]
    from utils.raceline import curvature_smooth, speed_profile, lap_time
    for name,line in test_lines:
        audit=footprint_screen(line,arrays)
        speed=speed_profile(line,.5,8.,6.,2.9,3.7)
        planned=lap_time(line,speed)
        peak=float(np.max(np.abs(curvature_smooth(line,span=.35))))
        screens.append(dict(line=name,**audit,planned_lap_s=planned,max_curvature_per_m=peak))
        if audit['poses_touching_occupied_samples']==0:
            ranked.append((peak,planned,name,line,audit))
    if not ranked:
        raise ValueError('No continuous route candidate passed the sampled body check: '+repr(screens))
    _,_,chosen,line,audit=min(ranked,key=lambda row:row[:2])
    if footprint_screen(center,arrays)['poses_touching_occupied_samples']:
        center=line.copy();left,right=widths(center)
    base='Qualifier2026Photo'
    lengths={}
    for reverse in (False,True):
        name=base+('_rev' if reverse else '')
        cc,l,r,rl=(center[::-1],right[::-1],left[::-1],line[::-1]) if reverse else (center,left,right,line)
        lengths[name]=save(OUT,name,base,reverse,occupancy,resolution,low,cc,l,r,rl)
    with (OUT/'map.pgm').open('wb') as handle:
        handle.write(f'P5\n{width} {height}\n255\n'.encode())
        handle.write(occupancy[::-1].tobytes())
    (OUT/'map.yaml').write_text(f'image: map.pgm\nresolution: {resolution}\norigin: [{low[0]:g}, {low[1]:g}, 0.0]\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n')
    report=dict(source='Photograph-derived provisional simulation geometry',
                source_image_sha256=hashlib.sha256(PHOTO.read_bytes()).hexdigest(),
                meters_per_rectified_pixel=scale,scale_measured=False,official_direction_verified=False,
                map_resolution_m=resolution,footprint_m=[.60,.30],
                course_bounds_m=list(floor.bounds),centerline_lengths_m=lengths,
                chosen_raceline=chosen,footprint_audit=audit,candidates=screens)
    (OUT/'map_report.json').write_text(json.dumps(report,indent=2)+'\n')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,(photo_ax,map_ax)=plt.subplots(1,2,figsize=(10,12),layout='constrained')
    photo_ax.imshow(rectified_photo());photo_ax.set_title('Rectified source reconstruction');photo_ax.axis('off')
    map_ax.imshow(occupancy,origin='lower',cmap='gray',extent=[low[0],low[0]+width*resolution,low[1],low[1]+height*resolution])
    map_ax.plot(*np.vstack([line,line[0]]).T,color='#1677d2',lw=1.7,label='Reference line')
    map_ax.set(xlabel='x (m)',ylabel='y (m)',aspect='equal',title=f'2026 qualifier photo estimate | ~{lengths[base]:.1f} m/lap')
    map_ax.legend(loc='upper right')
    fig.savefig(OUT/'map_comparison.png',dpi=145);plt.close(fig)
    print(json.dumps({k:report[k] for k in ('centerline_lengths_m','chosen_raceline','footprint_audit')},indent=2))


if __name__=='__main__':
    main()
