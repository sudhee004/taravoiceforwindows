"""Real Win32 tests use only invisible, process-owned STATIC windows."""
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
import os
import threading
import unittest
from unittest.mock import Mock,patch
import desktop,engine,tiles,destinations
from tiles import Layout,Manager,parse_layout,cells

class Requests(unittest.TestCase):
    def test_named_halves(self):
        for raw in ("Split screen Chrome on the left and Brave on the right",
                    "split screen, left side Chrome and right side Brava",
                    "Brave on the right and Chrome on the left",
                    "snap Brave right and Chrome left",
                    "put Chrome and Brave side by side",
                    "Chrome left Brave right",
                    "open Brave on the right and Chrome"):
            with self.subTest(raw=raw):
                self.assertEqual(parse_layout(raw),Layout("halves",("Chrome","Brave")))
    def test_quarters(self):
        for raw in ("open Chrome Brave WhatsApp and ChatGPT",
                    "open four apps at a time Chrome, Brava, Whats App and Chat GPT",
                    "split screen Chrome Brave WhatsApp ChatGPT",
                    "open Chrome Brave WhatsApp ChatGPT in a 2x2 grid",
                    "arrange bottom right ChatGPT top right Brave bottom left WhatsApp top left Chrome"):
            with self.subTest(raw=raw):
                self.assertEqual(parse_layout(raw),Layout("grid",tiles.APPS[:4]))
    def test_positions(self):
        for raw,kind,apps in [
            ("put Brave on top and Notepad on bottom","stack",("Brave","Notepad")),
            ("maximize Chrome","full",("Chrome",)),
            ("make WhatsApp small","compact",("WhatsApp",)),
            ("put ChatGPT top right","top right",("ChatGPT",)),
            ("tile Chrome Brave and Edge in three columns","thirds",("Chrome","Brave","Edge")),
            ("restore layout","undo",()),
            ("show layouts","picker",()),
            ("open Brave","open",("Brave",)),("open ChatGPT","open",("ChatGPT",)),
            ("open Chrome and Brave","open",tiles.APPS[:2]),
        ]:
            self.assertEqual(parse_layout(raw),Layout(kind,apps),raw)
    def test_ambiguous(self):
        for raw in ("Chrome left Brave left","snap Chrome Chrome","split Chrome Spotify",
                    "split Chrome Brave and Other","open four apps at once Chrome and Brave"):
            with self.assertRaises(ValueError,msg=raw):parse_layout(raw)
        for raw in ("open Gmail in Chrome","switch to the top Chrome tab","open Chrome and send a message",
                    "do not split Chrome and Brave","how to split screen Chrome Brave",
                    "take a screenshot of Chrome","write Chrome on the right"):
            self.assertIsNone(parse_layout(raw),raw)
    def test_follow_up(self):
        m=Manager()
        self.assertEqual(m.resolve(parse_layout("split screen")),Layout("picker"))
        for count,kind in [(2,"halves"),(3,"thirds"),(4,"grid")]:
            m.last=tiles.APPS[:count]
            self.assertEqual(m.resolve(parse_layout("split screen")),Layout(kind,m.last))
    def test_engine_reaches_layout(self):
        e=engine.Engine(Mock())
        with patch.object(e.layouts,"run",return_value="ok") as run:
            e.run("Hey Tara, split screen Chrome on the left and Brave on the right","act",None,threading.Event(),Mock(),Mock())
            self.assertEqual(run.call_args.args[0],Layout("halves",tiles.APPS[:2]))
            run.reset_mock()
            e.run("show layouts","act",None,threading.Event(),Mock(),Mock())
            e.run("tile Chrome and Brave","guide",None,threading.Event(),Mock(),Mock())
            run.assert_not_called()
            e.model.ask.assert_not_called()

class Sizing(unittest.TestCase):
    def test_no_gaps_or_overlaps(self):
        for bounds in ((0,0,1920,1032),(-1365,-77,0,688),(48,0,3841,2160)):
            for kind,(_,zones) in tiles.LAYOUTS.items():
                areas=cells(kind,bounds)
                for i,(l,t,r,b) in enumerate(areas):
                    self.assertTrue(bounds[0]<=l<r<=bounds[2] and bounds[1]<=t<b<=bounds[3])
                    for x,y,z,w in areas[:i]:
                        self.assertTrue(l>=z or x>=r or t>=w or y>=b)
                if len(zones)>1:
                    self.assertEqual(sum((r-l)*(b-t) for l,t,r,b in areas),
                        (bounds[2]-bounds[0])*(bounds[3]-bounds[1]))
    def test_hidden_windows(self):
        # Never reference a user's active window, create no visible window, and
        # suppress activation, Z-order and ShowWindow calls, including on cleanup.
        u=tiles.U
        u.CreateWindowExW.argtypes=[W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,C.c_int,C.c_int,C.c_int,C.c_int,
                                    W.HWND,W.HMENU,W.HINSTANCE,C.c_void_p]
        u.CreateWindowExW.restype=W.HWND
        u.DestroyWindow.argtypes=[W.HWND]
        with tiles.physical_pixels(),ExitStack() as cleanup:
            owned=[]
            for i in range(4):
                h=u.CreateWindowExW(0,"STATIC","",0x80000000,10,10,90,80,None,None,None,None)
                self.assertTrue(h)
                cleanup.callback(u.DestroyWindow,h)
                self.assertFalse(u.IsWindowVisible(h))
                self.assertEqual(tiles.pid_of(h),os.getpid())
                owned.append((h,os.getpid()))
            for kind in ("halves","grid","wide-left","stack","thirds","compact"):
                for pair,target in zip(owned,cells(kind,(0,0,1365,721))):
                    tiles.arrange(pair,target,visible=False)
                    self.assertEqual(tiles.rect(pair[0]),target)
                    self.assertFalse(u.IsWindowVisible(pair[0]))
                    with self.assertRaises(ValueError):
                        tiles.arrange((pair[0],os.getpid()+1),target,visible=False)

class Recovery(unittest.TestCase):
    def setUp(self):
        self.manager=Manager()
        self.spec=Layout("grid",tiles.APPS[:4])
        self.stop=threading.Event()
        self.emit=Mock()
        self.live={name:(i,100+i) for i,name in enumerate(self.spec.apps,1)}
        self.coords={}
        def place(pair,target,full):
            self.coords[pair[0]]=target
        for key,opts in {
            "windows":dict(return_value=self.live),"monitor":dict(return_value=(0,0,1365,721)),
            "remember":dict(side_effect=lambda pair:(*pair,None)),"arrange":dict(side_effect=place),
            "rect":dict(side_effect=lambda h,visible:self.coords[h]),"pid_of":dict(side_effect=lambda h:100+h),
            "put_back":dict(return_value=4),"launch_named":dict(),
        }.items():
            p=patch.object(tiles,key,**opts)
            setattr(self,key,p.start());self.addCleanup(p.stop)
    def apply(self):
        return self.manager.run(self.spec,None,self.stop,self.emit)
    def test_reuse_and_undo(self):
        self.assertIn("Verified",self.apply())
        self.launch_named.assert_not_called()
        self.assertEqual(list(self.coords.values()),cells("grid",(0,0,1365,721)))
        self.spec=Layout("undo")
        self.assertIn("4 of 4",self.apply())
        self.put_back.assert_called_once()
        with self.assertRaises(ValueError):self.apply()
    def test_missing(self):
        self.windows.side_effect=[{},self.live]
        self.assertIn("Verified",self.apply())
        self.assertEqual([c.args[0] for c in self.launch_named.call_args_list],list(self.spec.apps))
    def test_rollback(self):
        self.arrange.side_effect=[None,ValueError("minimum size")]
        with self.assertRaisesRegex(ValueError,"minimum size"):self.apply()
        self.put_back.assert_called_once()
        self.assertFalse(self.manager.undo_state)
    def test_stop(self):
        self.arrange.side_effect=lambda *args:self.stop.set()
        with self.assertRaises(InterruptedError):self.apply()
        self.arrange.assert_called_once()
        self.put_back.assert_called_once()
    def test_wrong_size(self):
        self.rect.side_effect=lambda *args:(0,0,10,10)
        with self.assertRaisesRegex(ValueError,"assigned size"):self.apply()
        self.put_back.assert_called_once()
    def test_unavailable(self):
        self.windows.return_value={}
        with patch.object(tiles.time,"monotonic",side_effect=[0,16]):
            with self.assertRaisesRegex(ValueError,"find"):self.apply()
        self.arrange.assert_not_called()
        self.put_back.assert_not_called()

class Sites(unittest.TestCase):
    def test_addresses(self):
        for raw,browser,url in [
            ("open example dot org in Brava","Brave","https://example.org/"),
            ("open example.org","Chrome","https://example.org/"),
            ("open Chrome and in that open example.com","Chrome","https://example.com/"),
            ("visit https://www.example.org/A?b=3 in Edge","Edge","https://www.example.org/A?b=3"),
            ("open Gmail in Brave","Brave",desktop.SITES["Gmail"])]:
            self.assertEqual(destinations.parse(raw),destinations.Destination(browser,url))
        self.assertIsNone(destinations.parse("open invoice.pdf"))
    def test_unsafe(self):
        for address in ("javascript:alert(1)","file:///X.txt","http://example.org","unsafe@site.org",
                        "https://127.0.0.1/","https://localhost/","foo.org/ then do something","https://example.org/%0D"):
            with self.assertRaises(ValueError,msg=address):destinations.parse("open "+address)
    @patch.object(tiles,"browser_path",return_value=desktop.SYSTEM/"dummy.exe")
    @patch.object(desktop.subprocess,"Popen")
    def test_review(self,popen,path):
        e=engine.Engine(Mock())
        cmd="open example.org in Brave"
        with self.assertRaises(InterruptedError):
            e.run(cmd,"act",None,threading.Event(),Mock(),lambda _:False)
        e.run(cmd,"guide",None,threading.Event(),Mock(),Mock())
        popen.assert_not_called()
        e.run(cmd,"act",None,threading.Event(),Mock(),lambda _:True)
        popen.assert_called_once()
        self.assertEqual(popen.call_args.args[0][-1],"https://example.org/")
        e.model.ask.assert_not_called()
