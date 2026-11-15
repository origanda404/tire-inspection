import io
import tempfile
import unittest
from PIL import Image
from fastapi.testclient import TestClient
from field_app.camera import PiCamera
from field_app.server import create_app
from test_review_fixes import Device, Request


class ExposureRequest(Request):
    def get_metadata(self):
        controls=self.device.settings
        return {'ExposureTime':controls.get('ExposureTime',10000),
                'AnalogueGain':controls.get('AnalogueGain',2.0)}


class ExposureDevice(Device):
    camera_controls={'AeEnable':(False,True,True),'ExposureTime':(100,80000,10000),
                     'AnalogueGain':(1.0,16.0,1.0),'ExposureTimeMode':(0,1,0),'AnalogueGainMode':(0,1,0)}
    def __init__(self):
        super().__init__()
        self.settings={}
        self.started=False
    def set_controls(self,settings):
        assert not self.started, 'Controls must be applied before starting'
        self.settings=settings
    def start(self):
        self.started=True
    def capture_request(self,**kwargs):
        kwargs['signal_function'](ExposureRequest(self))


class ExposureTests(unittest.TestCase):
    def setUp(self):
        self.camera=PiCamera(ExposureDevice)
        self.camera.start()
    def tearDown(self):
        self.camera.close()
    def test_manual_metadata_preview_and_reconnect(self):
        old=self.camera.device
        self.camera.set_exposure('manual',2000,4)
        self.assertTrue(old.closed)
        self.assertEqual(self.camera.device.settings['ExposureTimeMode'],1)
        data,meta=self.camera.jpeg()
        self.assertEqual(meta['ExposureTime'],2000)
        self.assertEqual(meta['AnalogueGain'],4)
        self.assertEqual(meta['exposure_requested'],{'mode':'manual','exposure_us':2000,'gain':4})
        self.assertEqual(Image.open(io.BytesIO(data)).size,(1280,960))
        self.assertEqual(self.camera.preview()[1]['exposure_us'],2000)
        self.camera.restart()
        self.assertEqual(self.camera.jpeg()[1]['ExposureTime'],2000)
    def test_auto_after_manual_restores_automatic_controls(self):
        self.camera.set_exposure('manual',4000,2)
        self.camera.set_exposure('auto')
        controls=self.camera.device.settings
        self.assertTrue(controls['AeEnable'])
        self.assertEqual(controls['ExposureTimeMode'],0)
        self.assertNotIn('ExposureTime',controls)
        self.assertEqual(self.camera.jpeg()[1]['exposure_requested']['mode'],'auto')
    def test_invalid_values_leave_running_camera_unchanged(self):
        old=self.camera.device
        for mode,us,gain in [('manual',1,1),('manual',70000,1),('manual',4000,20),
                             ('manual',4000,float('nan')),('wrong',4000,1)]:
            with self.assertRaises(ValueError):
                self.camera.set_exposure(mode,us,gain)
            self.assertIs(self.camera.device,old)
            self.assertFalse(old.closed)
    def test_closed_camera_rejects_setting(self):
        self.camera.close()
        with self.assertRaises(RuntimeError):
            self.camera.set_exposure('manual',2000,2)
    def test_api_validation_and_saved_export_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            with TestClient(create_app(directory,camera=self.camera),headers={'X-Tire-Client':'field-ui'}) as client:
                for body in [{'mode':'manual','exposure_us':0},{'mode':'manual','exposure_us':1.5},
                             {'mode':'manual','exposure_us':4000,'gain':20}]:
                    self.assertEqual(client.put('/api/camera/exposure',json=body).status_code,422)
                self.assertEqual(client.put('/api/camera/exposure',headers={'Origin':'http://evil.example'},json={}).status_code,403)
                response=client.put('/api/camera/exposure',json={'mode':'manual','exposure_us':4000,'gain':2})
                self.assertEqual(response.status_code,200,response.text)
                sid=client.post('/api/sessions',json={'tire_id':'EXPOSURE','operator':'test','source':'camera'}).json()['id']
                result=client.post(f'/api/sessions/{sid}/capture')
                self.assertEqual(result.status_code,200,result.text)
                metadata=result.json()['images'][0]['camera_metadata']
                self.assertEqual(metadata['exposure_requested']['exposure_us'],4000)
                self.assertEqual(metadata['ExposureTime'],4000)
                preview=client.get('/api/camera/preview')
                self.assertEqual(preview.headers['x-exposure-us'],'4000')
                self.assertEqual(preview.headers['x-analogue-gain'],'2.0')
                import zipfile,json
                export=client.get(f'/api/sessions/{sid}/export')
                with zipfile.ZipFile(io.BytesIO(export.content)) as archive:
                    saved=json.loads(archive.read('session.json'))
                self.assertEqual(saved['images'][0]['camera_metadata'],metadata)
