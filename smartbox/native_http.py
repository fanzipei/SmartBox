"""Adapt authenticated requests to SmartBox business handlers without a second listener."""
import io


class DesktopHTTP:
    def __init__(self, engine, handler, secret):
        self.transport = engine.Server()
        self.secret = secret
        self.server_address = ('127.0.0.1', self.transport.port)

        class Request(handler):
            def __init__(self, server, method, path, host, body, reply):
                self.path = path
                self.server = server
                self.client_address = ('127.0.0.1', 0)
                self.headers = {'Host':host, 'Content-Length':str(len(body))}
                self.rfile = io.BytesIO(body)
                self.wfile = reply
                self.command = method
                self.requestline = method+' '+path+' HTTP/1.1'
                self.request_version = 'HTTP/1.1'
                if method == 'GET':
                    self.do_GET()
                else:
                    self.do_POST()

            def authorized(self):
                # Only reached from the Rust listener after bearer and origin checks.
                return True

        self.request = Request

    def serve_forever(self):
        self.transport.serve(self.secret, lambda *args:self.request(self,*args))

    def shutdown(self):
        self.transport.shutdown()

    def server_close(self):
        self.shutdown()
