import os
import socket
import struct
import unittest
from unittest.mock import Mock, patch
from advbr_websigner import daemon, protocol, channel, paths, cli, display
from advbr_websigner.errors import FramingError, ProtocolError


class FinalReview(unittest.TestCase):
    def setUp(self):
        self.d = daemon.WebSignerDaemon()
        self.addCleanup(self.d._wake.close)

    def test_before_first_write(self):
        for reason in ("exit", "disconnect", "timeout"):
            with self.subTest(reason=reason):
                a, b = socket.socketpair()
                with a, b:
                    self.d.stop_event.clear()
                    proc = Mock()
                    proc.backend.name = "mock"
                    def prepare():
                        if reason == "exit":
                            self.d.request_stop()
                        elif reason == "disconnect":
                            b.close()
                        else:
                            import time
                            time.sleep(.04)
                        return proc
                    self.d._ensure_ui = prepare
                    self.d.requests = daemon.RequestFactory(.02 if reason == "timeout" else 5)
                    result = self.d._dispatch_request(a, b'{"command":"dummy"}')
                    self.assertTrue(protocol.is_error(result))
                    proc.send.assert_not_called()

    def test_no_read_after_partial(self):
        proc = Mock()
        self.d._ensure_ui = lambda: proc
        proc.send.return_value = channel.DeliveryState.PARTIAL
        self.assertIn(b"advbr_indeterminate", self.d.handle_request(b'{"command":"dummy"}'))
        proc.receive.assert_not_called()

    def test_duplicate_key(self):
        with self.assertRaises(ProtocolError):
            protocol.classify(b'{"command":"dummy","command":"getVersion"}')

    def test_response_cap_before_body(self):
        a, b = socket.socketpair()
        with a, b:
            a.sendall(struct.pack("<I", 1048577))
            with self.assertRaises(FramingError):
                channel.read_frame_fd(b.fileno(), .2)

    def test_admin_component(self):
        self.assertNotEqual(paths.admin_socket_path(), paths.admin_socket_path("certisign"))

    def test_session_changes_during_query(self):
        self.d.display = ":71"
        self.d.compositor = Mock()
        def change(_):
            self.d._ui_generation += 1
            return Mock(visible=True)
        self.d.compositor.find_xwayland.side_effect = change
        self.d._sync_window(True, self.d._ui_generation)
        self.d.compositor.conceal.assert_not_called()

    def test_no_admin_options(self):
        with patch.dict(os.environ, ADVBR_TEST_MODE="0"):
            for arg in ("--backend-cmd=dummy", "--signer-arg=x", "--component=other"):
                with self.assertRaises(SystemExit):
                    cli.filter_browser_arguments([arg])

    def test_foreign_x_resources(self):
        with patch.object(display, "unlink_if_owned") as unlink:
            session = display.XwaylandSession(9999, "/tmp")
            session.stop()
            unlink.assert_called_once_with(session.auth_path)
