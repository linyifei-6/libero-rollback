"""Sensor-only detail views for comparing two observations."""
from io import BytesIO

import numpy as np
from PIL import Image


def detail_views(images):
    """Append the same magnified fixed-camera region to both inputs."""
    keys = sorted(images)
    if len(keys) != 2:
        raise ValueError("expected a reference and a current observation")
    views = [Image.open(BytesIO(images[k])).convert("RGB") for k in keys]
    w,h = views[0].size
    if views[1].size != (w,h) or w != 2*h:
        return images
    fixed = [np.asarray(v, dtype=np.int16)[:,:h] for v in views]
    energy = np.max(np.abs(fixed[0] - fixed[1]),axis=2)
    radius = max(1,h//8)
    integral = np.pad(energy,((1,0),(1,0))).cumsum(0).cumsum(1)
    size = 2*radius
    sums = integral[size:,size:]-integral[:-size,size:]-integral[size:,:-size]+integral[:-size,:-size]
    y,x = np.unravel_index(sums.argmax(),sums.shape)
    side = min(h,2*size)
    x,y = (max(0,min(h-side,int(v)-radius)) for v in (x,y))
    result = {}
    for k,v in zip(keys, views, strict=True):
        canvas = Image.new("RGB",(w,h+h//2))
        canvas.paste(v)
        # Lower row shows a contextual crop followed by a tighter crop. Both
        # positions are identical across frames, independent of the simulator.
        for col, box in enumerate(((x,y,x+side,y+side),(int(x+radius),int(y+radius),int(x+3*radius),int(y+3*radius)))):
            crop = v.crop(box).resize((h//2,h//2),Image.Resampling.BICUBIC)
            canvas.paste(crop,(col*(h//2),h))
        with BytesIO() as buf:
            canvas.save(buf,format="JPEG",quality=85)
            result[k]=buf.getvalue()
    return result
