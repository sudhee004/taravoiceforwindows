"""Virtual registry only. Do not change any real Windows startup preference."""
import unittest
from unittest.mock import MagicMock,patch
import startup

class SignIn(unittest.TestCase):
    def setUp(self):
        self.virtual={}
        key=MagicMock()
        def read(handle,name):
            if name not in self.virtual:raise FileNotFoundError()
            return self.virtual[name]
        def write(handle,name,reserved,kind,value):
            self.virtual[name]=value,kind
        registry=MagicMock()
        registry.REG_SZ=1
        registry.OpenKey.return_value=registry.CreateKeyEx.return_value=key
        registry.QueryValueEx.side_effect=read
        registry.SetValueEx.side_effect=write
        registry.DeleteValue.side_effect=lambda handle,name:self.virtual.pop(name)
        p=patch.object(startup,"winreg",registry)
        p.start();self.addCleanup(p.stop)
        self.reg=registry

    def test_explicit_choice(self):
        self.assertEqual(startup.current(),"off")
        self.assertFalse(startup.voice_requested(["--sign-in","voice"]))
        startup.apply("muted")
        self.assertEqual(startup.current(),"muted")
        self.assertFalse(startup.voice_requested(["--sign-in","voice"]))
        startup.apply("voice")
        self.assertTrue(startup.voice_requested(["--sign-in","voice"]))
        self.assertFalse(startup.voice_requested([]))
        self.assertFalse(startup.voice_requested(["--sign-in","muted"]))
        startup.apply("off")
        self.assertEqual(self.virtual,{})
    def test_conflict(self):
        self.virtual[startup.ENTRY]="other program",1
        with self.assertRaises(ValueError):startup.apply("voice")
        with self.assertRaises(ValueError):startup.apply("off")
        self.reg.DeleteValue.assert_not_called()
        self.reg.SetValueEx.assert_not_called()
        self.assertFalse(startup.voice_requested(["--sign-in","voice"]))
    def test_denied(self):
        self.reg.OpenKey.side_effect=PermissionError()
        self.assertFalse(startup.voice_requested(["--sign-in","voice"]))
        with self.assertRaises(PermissionError):startup.apply("muted")
        self.reg.SetValueEx.assert_not_called()
    def test_duplicate(self):
        startup.apply("voice")
        startup.apply("voice")
        self.reg.SetValueEx.assert_called_once()
