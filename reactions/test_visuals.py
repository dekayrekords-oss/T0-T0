import math
import unittest
from reactions.visuals import render_frame, visual_signature

def reaction(variant=0):
    return {"id":"r", "family":"demo", "variant":variant, "duration_ms":1800,
            "display":{"eye_shape":"round","mouth":"smile","gaze_x":variant-4,"gaze_y":0,
            "brow":0,"color":"#65f4ef","accent":"spark","amplitude":3,"phase":variant}}

class VisualTests(unittest.TestCase):
    def test_deterministic_rgb_nonblank(self):
        a=render_frame(reaction(),500); self.assertEqual(a.mode,"RGB")
        self.assertEqual(list(a.getdata()),list(render_frame(reaction(),500).getdata()))
        self.assertGreater(len(set(a.getdata())),2)
    def test_size_scaling(self):
        self.assertEqual(render_frame(reaction(),-100,size=64).size,(64,64))
        self.assertEqual(render_frame(reaction(),999999,size=240).size,(240,240))
        self.assertGreater(sum(p!=(5,11,22) for p in render_frame(reaction(),500,size=64).getdata()),20)
        im=render_frame(reaction(),500,size=64)
        self.assertGreater(sum(p!=(5,11,22) for y in range(32,60) for p in [im.getpixel((x,y)) for x in range(64)]),0)
    def test_rejects_bad_values(self):
        for bad in (True,math.inf,math.nan,"1"):
            with self.assertRaises(ValueError): render_frame(reaction(),bad)
        for key in ("eye_shape","mouth","accent"):
            bad=reaction(); bad["display"][key]=[]
            with self.assertRaises(ValueError): render_frame(bad,0)
    def test_signatures_and_eye_geometry(self):
        self.assertNotEqual(visual_signature(reaction()),visual_signature(reaction(1)))
        self.assertNotEqual(list(render_frame(reaction(),700).getdata()),list(render_frame(reaction(1),700).getdata()))
        images=[]
        for eye in ("round","wide","squint","smile","sleepy","wink","asymmetric","focus"):
            r=reaction(); r["display"]["eye_shape"]=eye; images.append(tuple(render_frame(r,700).getdata()))
        self.assertGreater(len(set(images)),5)
        normal=reaction(); wink=reaction(); wink["display"]["eye_shape"]="wink"
        n=render_frame(normal,700,size=240); w=render_frame(wink,700,size=240)
        left=[n.getpixel((x,y)) for y in range(75,135) for x in range(45,105)]
        right=[n.getpixel((x,y)) for y in range(75,135) for x in range(135,195)]
        wleft=[w.getpixel((x,y)) for y in range(75,135) for x in range(45,105)]
        wright=[w.getpixel((x,y)) for y in range(75,135) for x in range(135,195)]
        self.assertEqual(left,wleft); self.assertNotEqual(right,wright)
    def test_malformed_range(self):
        bad=reaction(); bad["display"]["gaze_x"]=99
        with self.assertRaises(ValueError): render_frame(bad,0)

if __name__ == "__main__": unittest.main()
