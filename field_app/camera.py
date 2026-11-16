"""One camera owner, bounded waits and latest-frame preview (no frame backlog)."""
import io
import json
import math
import threading
import time
from importlib.metadata import version, PackageNotFoundError

from PIL import Image


class PiCamera:
    CAPTURE_TIMEOUT = 2.0
    FRAME_TIMEOUT = 3.0
    PREVIEW_PERIOD = 0.1

    def __init__(self, device_factory=None):
        self.lock = threading.RLock()  # lifecycle only, never held by HTTP frame readers
        self.condition = threading.Condition()
        self.device = None
        self.factory = device_factory
        self.worker = None
        self.stop_event = threading.Event()
        self.generation = 0
        self.sequence = 0
        self.frame = None
        self.error = ''
        self.active_until = 0
        self.configuration = {}
        self.properties = {}
        self.focus_lock_requested = False
        self.exposure_requested = {"mode": "auto", "exposure_us": 4000, "gain": 1.0}

    def start(self):
        with self.lock:
            if self.device is not None and self.worker and self.worker.is_alive() and not self.error:
                return
            self._close()
            self._open()

    def restart(self):
        with self.lock:
            self._close()
            self._open()

    @staticmethod
    def _exposure_controls(device, settings):
        mode, duration, gain = settings['mode'], settings['exposure_us'], settings['gain']
        if mode not in ('auto', 'manual'):
            raise ValueError('Exposure mode must be auto or manual')
        if mode == 'auto':
            controls = {'AeEnable': True} if 'AeEnable' in device.camera_controls else {}
        else:
            if (isinstance(duration, bool) or not isinstance(duration, int)
                    or not 1 <= duration <= 66666 or not math.isfinite(gain) or not 1 <= gain <= 32):
                raise ValueError('Exposure must be 1–66666 microseconds and gain 1–32')
            controls = {'AeEnable': False, 'ExposureTime': duration, 'AnalogueGain': gain}
            for name, value in (('ExposureTime', duration), ('AnalogueGain', gain)):
                limits = device.camera_controls.get(name)
                if limits is None:
                    raise ValueError('Camera does not support ' + name)
                low, high = limits[:2]
                if value < low or (high > 0 and value > high):
                    raise ValueError(f'{name} outside camera range: {low}–{high}')
            if 'AeEnable' not in device.camera_controls:
                controls.pop('AeEnable')
        # New libcamera versions expose independent auto/manual modes (0/1).
        for name in ('ExposureTimeMode', 'AnalogueGainMode'):
            if name in device.camera_controls:
                controls[name] = 1 if mode == 'manual' else 0
        return controls

    def set_exposure(self, mode, exposure_us=4000, gain=1.0):
        settings = dict(mode=mode, exposure_us=exposure_us, gain=gain)
        with self.lock:
            if self.device is None:
                raise RuntimeError('เปิดกล้องก่อนปรับเวลารับแสง')
            self._exposure_controls(self.device, settings)  # Reject invalid input before stopping.
            previous = self.exposure_requested
            self._close()  # Invalidates old readers and drains the sole producer.
            self.exposure_requested = settings
            try:
                self._open()  # Apply before start, avoiding frames queued with old controls.
            except Exception:
                self.exposure_requested = previous
                raise
            return self.diagnostics()

    def set_focus_lock(self, locked):
        with self.lock:
            if self.device is None:
                raise RuntimeError('เปิดกล้องก่อนตั้งโฟกัส')
            if 'AfPause' not in self.device.camera_controls:
                raise ValueError('กล้องไม่รองรับการล็อกโฟกัส')
            from libcamera import controls
            pause = controls.AfPauseEnum.Deferred if locked else controls.AfPauseEnum.Resume
            self.device.set_controls({'AfPause': pause})
            self.focus_lock_requested = locked

    @staticmethod
    def _focus_state(metadata):
        # libcamera reports the autofocus and pause states per frame.
        if metadata.get('AfPauseState') == 2:
            return 'locked' if metadata.get('AfState') == 2 else 'lock_failed'
        if metadata.get('AfPauseState') == 1:
            return 'locking'
        return {0: 'idle', 1: 'scanning', 2: 'focused', 3: 'failed'}.get(
            metadata.get('AfState'), 'unknown')

    def _open(self):
        self.focus_lock_requested = False
        if self.factory is None:
            from picamera2 import Picamera2
            device = Picamera2()
        else:
            device = self.factory()
        try:
            controls = {'FrameDurationLimits': (66666, 66666)}  # 15fps sensor target, verify on Pi
            if 'AfMode' in device.camera_controls:
                from libcamera import controls as lc_controls
                controls['AfMode'] = lc_controls.AfModeEnum.Continuous
            config = device.create_preview_configuration(
                main={'size': (1280, 960), 'format': 'BGR888'},
                raw=None, buffer_count=4, queue=False, controls=controls)
            device.configure(config)
            exposure_controls = self._exposure_controls(device, self.exposure_requested)
            if exposure_controls:
                device.set_controls(exposure_controls)
            device.start()
            with self.condition:
                self.device = device
                self.configuration = json.loads(json.dumps(device.camera_configuration(), default=str))
                self.properties = json.loads(json.dumps(device.camera_properties, default=str))
                self.error = ''
                self.frame = None
                self.stop_event.clear()
                self.active_until = time.monotonic() + 1
                self.worker = threading.Thread(target=self._produce, args=(device,), daemon=True,
                                               name='tire-camera')
                self.worker.start()
        except Exception:
            device.close()
            self.device = None
            raise

    def _capture_request(self, device):
        # A timed-out synchronous capture can still complete later and retain a
        # camera buffer. The callback releases late results instead of leaking them.
        ready = threading.Event()
        guard = threading.Lock()
        result = {}
        abandoned = False

        def completed(job):
            try:
                request = device.wait(job)
            except Exception as exc:
                with guard:
                    result['error'] = exc
                    ready.set()
                return
            with guard:
                if abandoned:
                    request.release()
                else:
                    result['request'] = request
                ready.set()

        device.capture_request(wait=False, signal_function=completed, flush=True)
        if not ready.wait(self.CAPTURE_TIMEOUT):
            with guard:
                abandoned = True
                late = result.pop('request', None)
            if late is not None:
                late.release()
            raise TimeoutError('Timed out waiting for a camera frame')
        if 'error' in result:
            raise result['error']
        return result['request']

    def _produce(self, device):
        try:
            while not self.stop_event.is_set():
                with self.condition:
                    while time.monotonic() >= self.active_until and not self.stop_event.is_set():
                        self.condition.wait()
                if self.stop_event.is_set():
                    break
                started = time.monotonic()
                # flush requests a frame exposed after this call. Always release its buffer.
                request = self._capture_request(device)
                try:
                    full = request.make_image('main').copy()
                    metadata = json.loads(json.dumps(request.get_metadata(), default=str))
                finally:
                    request.release()
                preview = full.resize((640, 480), Image.Resampling.BILINEAR)
                output = io.BytesIO()
                preview.save(output, format='JPEG', quality=75)
                finished = time.monotonic()
                metadata['focus_lock_supported'] = 'AfPause' in device.camera_controls
                metadata['exposure_requested'] = dict(self.exposure_requested)
                metadata['camera_configuration'] = self.configuration
                metadata['camera_properties'] = self.properties
                metadata['capture_pipeline_ms'] = round((finished - started) * 1000, 1)
                with self.condition:
                    if self.stop_event.is_set():
                        break
                    self.sequence += 1
                    self.frame = (self.sequence, full, output.getvalue(), metadata, finished, started)
                    self.condition.notify_all()
                self.stop_event.wait(max(0, self.PREVIEW_PERIOD - (time.monotonic() - started)))
        except Exception as exc:
            with self.condition:
                self.error = str(exc) or type(exc).__name__
                self.frame = None  # Never display an old image as a healthy live feed.
                self.condition.notify_all()

    def _read(self, fresh=False, accept=None, timeout_message=None):
        requested = time.monotonic()
        deadline = requested + self.FRAME_TIMEOUT
        with self.condition:
            generation = self.generation
            self.active_until = deadline
            self.condition.notify_all()
            while True:
                if generation != self.generation or self.device is None or self.stop_event.is_set():
                    raise RuntimeError('กล้องยังไม่เปิดหรือกำลังเชื่อมต่อใหม่')
                if self.error:
                    raise RuntimeError('กล้องขัดข้อง กรุณาเชื่อมต่อใหม่: ' + self.error)
                frame = self.frame
                if (frame and time.monotonic() - frame[4] < 1
                        and (not fresh or frame[5] >= requested)
                        and (accept is None or accept(frame[3]))):
                    self.active_until = time.monotonic() + 0.5
                    return frame
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(timeout_message or 'กล้องไม่ส่งภาพภายในเวลาที่กำหนด กรุณาเชื่อมต่อใหม่')
                self.condition.wait(remaining)

    def preview(self):
        frame = self._read()
        return frame[2], {'sequence': frame[0], 'age_ms': round((time.monotonic() - frame[4]) * 1000, 1),
                          'exposure_us': frame[3].get('ExposureTime'),
                          'analogue_gain': frame[3].get('AnalogueGain'),
                          'focus_state': self._focus_state(frame[3]),
                          'focus_lock_supported': frame[3]['focus_lock_supported']}

    def jpeg(self):
        with self.lock:
            frame = self._capture_focused_frame()
        output = io.BytesIO()
        frame[1].save(output, format='JPEG', quality=90)
        metadata = dict(frame[3], frame_sequence=frame[0], colour_processing='Picamera2 RGB; no inversion')
        return output.getvalue(), metadata

    def _capture_focused_frame(self):
        # The caller holds the camera lifecycle lock until the selected frame is copied.
        if self.device is None or 'AfPause' not in self.device.camera_controls:
            return self._read(fresh=True)

        focus_error = 'หาโฟกัสไม่สำเร็จ จัดยางให้นิ่ง จัดแสง แล้วลองถ่ายอีกครั้ง'
        locked_or_failed = ('locked', 'lock_failed')
        restore_auto = not self.focus_lock_requested
        if restore_auto:
            focus = self._read(fresh=True, accept=lambda m: self._focus_state(m) in ('focused', 'failed'),
                               timeout_message=focus_error)
            if self._focus_state(focus[3]) == 'failed':
                # Reopening starts a new continuous AF scan with the same exposure settings.
                self.restart()
                self._read(fresh=True, accept=lambda m: self._focus_state(m) == 'focused',
                           timeout_message=focus_error)
            self.set_focus_lock(True)
        try:
            frame = self._read(fresh=True, accept=lambda m: self._focus_state(m) in locked_or_failed,
                               timeout_message='กล้องยังไม่ยืนยันการล็อกโฟกัส ลองถ่ายใหม่')
            if self._focus_state(frame[3]) != 'locked':
                raise RuntimeError(focus_error if restore_auto else 'ปลดล็อกโฟกัสเดิมแล้วลองถ่ายใหม่')
            return frame
        finally:
            if restore_auto:
                self.set_focus_lock(False)

    def diagnostics(self):
        with self.condition:
            frame = self.frame
            try:
                package_version = version('picamera2')
            except PackageNotFoundError:
                package_version = 'not installed as a Python distribution'
            return {'open': self.device is not None, 'error': self.error,
                    'worker_alive': bool(self.worker and self.worker.is_alive()),
                    'picamera2_version': package_version, 'configuration': self.configuration,
                    'exposure_requested': dict(self.exposure_requested),
                    'properties': self.properties, 'sequence': frame[0] if frame else None,
                    'frame_age_ms': round((time.monotonic() - frame[4]) * 1000, 1) if frame else None,
                    'metadata': frame[3] if frame else None,
                    'preview_size': [640, 480], 'capture_size': [1280, 960],
                    'colour_processing': 'Picamera2 make_image; no channel swap or inversion'}

    def _close(self):
        with self.condition:
            self.generation += 1
            self.stop_event.set()
            self.frame = None
            self.condition.notify_all()
        if self.worker:
            self.worker.join(timeout=self.FRAME_TIMEOUT + 1)
            if self.worker.is_alive():
                raise RuntimeError('กล้องหยุดไม่สำเร็จ กรุณาปิดและเปิดโปรแกรมใหม่')
        device = self.device
        try:
            if device is not None:
                try:
                    device.stop()
                finally:
                    device.close()
        finally:
            with self.condition:
                self.device = None
                self.worker = None
                self.frame = None
                self.condition.notify_all()

    def close(self):
        with self.lock:
            self._close()
