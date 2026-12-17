import os
os.environ['QT_QPA_PLATFORM']='offscreen'
import window
from unittest.mock import patch, Mock
from PySide6.QtWidgets import QApplication
app=QApplication([])
with patch.object(window,'foreground',return_value=None):
    ui=window.Window()
    ui.request=Mock()
    ui.on_speech({'event':'wake'})
    for phrase in ('as','AS.','um','Open','in that','open the','and then','Hey Tara, as'):
        ui.on_speech({'event':'request','text':phrase})
    ui.request.assert_not_called()
    assert ui.card.state=='listening'
    for phrase in ('Open Notepad','Open email in a Chrome','Open WhatsApp','Next tab','Gmail'):
        ui.on_speech({'event':'request','text':phrase})
        ui.request.assert_called_with(phrase,'act')
    assert ui.request.call_count==5
    ui.job=window.Job()
    ui.job.waiting=True
    ui.on_speech({'event':'request','text':'as'})
    assert not ui.job.answer.is_set()
    ui.on_speech({'event':'request','text':'cancel'})
    assert ui.job.answer.is_set() and not ui.job.allow
    ui.close()
print('Eight fragments withheld, five intact requests accepted, no accidental approval.')
