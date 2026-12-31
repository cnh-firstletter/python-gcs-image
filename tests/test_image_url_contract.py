"""FLT-767B: contract tests for the existing image URL issuing API (main.py).

These tests pin the current HTTP behaviour of ``GET /image-url`` so that the
later Python 3 runtime migration can detect API compatibility regressions.

The file has two clearly separated parts:

1. App Engine SDK substitution
   Only the App Engine SDK names imported by main.py
   (``google.appengine.api.images`` and ``google.appengine.api.wrap_wsgi_app``)
   are replaced. They are injected into ``sys.modules`` only while a test runs
   and are restored afterwards. Flask and main.py itself run for real.
   The ``wrap_wsgi_app`` stand-in returns a separate WSGI wrapper that
   forwards each request to the original app, so a missing middleware hookup
   is detectable.

2. HTTP contract tests
   The real Flask app from main.py is exercised through the Flask test
   client. Expected status codes, error messages and call arguments are
   written here as explicit literals taken from the current main.py.

Run (no network, no Google SDK required):

    python3 -B -m unittest discover -s tests -p 'test_image_url_contract.py' -v
"""

import importlib.util
import json
import os
import sys
import types
import unittest
from unittest import mock


# ---------------------------------------------------------------------------
# Part 1. App Engine SDK substitution
# ---------------------------------------------------------------------------

MAIN_PY_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'main.py')

# Module name used for main.py while under test. A dedicated name avoids
# clashing with any other module called "main".
MAIN_MODULE_NAME = 'flt767_image_url_main_under_test'


def build_appengine_stub_modules():
    """Return (modules, images_stub) replacing the App Engine SDK imports.

    A new set of modules, exception classes and get_serving_url Mock is built
    on every call so that no state is shared between tests.
    """
    images = types.ModuleType('google.appengine.api.images')

    # Three independent Exception subclasses (none inherits from another),
    # so each ``except`` clause in main.py can only match its own error.
    images.AccessDeniedError = type('AccessDeniedError', (Exception,), {})
    images.ObjectNotFoundError = type('ObjectNotFoundError', (Exception,), {})
    images.TransformationError = type('TransformationError', (Exception,), {})

    # Only the SDK call is mocked; the response logic stays in main.py.
    images.get_serving_url = mock.Mock(name='images.get_serving_url')

    google = types.ModuleType('google')
    google.__path__ = []
    appengine = types.ModuleType('google.appengine')
    appengine.__path__ = []
    api = types.ModuleType('google.appengine.api')
    api.__path__ = []

    google.appengine = appengine
    appengine.api = api
    api.images = images
    api.wrap_wsgi_app = build_wrap_wsgi_app_stub()

    modules = {
        'google': google,
        'google.appengine': appengine,
        'google.appengine.api': api,
        'google.appengine.api.images': images,
    }
    return modules, images


def build_wrap_wsgi_app_stub():
    """Return a Mock standing in for google.appengine.api.wrap_wsgi_app.

    Each call returns a new, distinct WSGI callable that records the requests
    passing through it and forwards them to the original WSGI app. Created
    wrappers are kept in ``stub.wrappers``.
    """
    def wrap(wsgi_app):
        def wrapper(environ, start_response):
            wrapper.request_count += 1
            return wsgi_app(environ, start_response)
        wrapper.request_count = 0
        wrapper.wrapped_app = wsgi_app
        stub.wrappers.append(wrapper)
        return wrapper

    stub = mock.Mock(name='wrap_wsgi_app', side_effect=wrap)
    stub.wrappers = []
    return stub


def load_main_module():
    """Execute the real main.py and return the resulting module.

    Must be called while the stub modules are present in sys.modules.
    The module is registered in sys.modules so Flask can resolve its root
    path; the surrounding patch.dict removes it again afterwards.
    """
    spec = importlib.util.spec_from_file_location(MAIN_MODULE_NAME, MAIN_PY_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[MAIN_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Part 2. HTTP contract tests
# ---------------------------------------------------------------------------

BUCKET = 'fixture-bucket.example.invalid'
IMAGE = 'invitations/demo-001/gallery/sample-001.jpg'
EXPECTED_GS_FILENAME = (
    '/gs/fixture-bucket.example.invalid/'
    'invitations/demo-001/gallery/sample-001.jpg')

MISSING_PARAM_MESSAGE = 'Missing `bucket` or `image` parameter.'
ACCESS_DENIED_MESSAGE = (
    'Ensure the GAE service account has access to the object in '
    'Google Cloud Storage.')
OBJECT_NOT_FOUND_MESSAGE = 'The object was not found.'
TRANSFORMATION_MESSAGE = (
    'There was a problem transforming the image. Ensure the GAE service '
    'account has access to the object in Google Cloud Storage.')


class ImageUrlContractTest(unittest.TestCase):

    def setUp(self):
        modules, self.images = build_appengine_stub_modules()

        # Inject the stubs only for the duration of this test. patch.dict
        # restores sys.modules (including removing main.py) on cleanup.
        sys_modules_patch = mock.patch.dict(sys.modules, modules)
        sys_modules_patch.start()
        self.addCleanup(sys_modules_patch.stop)

        self.wrap_wsgi_app = modules['google.appengine.api'].wrap_wsgi_app

        self.main = main = load_main_module()
        self.client = main.app.test_client()
        self.get_serving_url = self.images.get_serving_url

    # -- helpers ------------------------------------------------------------

    def get_image_url(self, query):
        return self.client.get('/image-url', query_string=query)

    def assert_json_response(self, response, status, expected_body):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.mimetype, 'application/json')
        self.assertEqual(json.loads(response.get_data(as_text=True)),
                         expected_body)

    # -- A. successful issuing ---------------------------------------------

    def test_01_success_returns_serving_url(self):
        self.get_serving_url.return_value = 'https://images.example.invalid/fixture-001'

        response = self.get_image_url({'bucket': BUCKET, 'image': IMAGE})

        self.assert_json_response(
            response, 200,
            {'image_url': 'https://images.example.invalid/fixture-001'})
        body = json.loads(response.get_data(as_text=True))
        self.assertIsInstance(body['image_url'], str)
        # Exact call: positional None plus filename only; no size, crop,
        # secure_url or other extra arguments.
        self.get_serving_url.assert_called_once_with(
            None, filename=EXPECTED_GS_FILENAME)

    def test_02_success_returns_http_url_unchanged(self):
        # HTTPS normalisation is the caller's (Creator's) job, not the issuer's.
        self.get_serving_url.return_value = 'http://images.example.invalid/fixture-002'

        response = self.get_image_url({'bucket': BUCKET, 'image': IMAGE})

        self.assert_json_response(
            response, 200,
            {'image_url': 'http://images.example.invalid/fixture-002'})
        self.get_serving_url.assert_called_once_with(
            None, filename=EXPECTED_GS_FILENAME)

    # -- B. request parameter errors ---------------------------------------

    def assert_missing_param_error(self, query):
        response = self.get_image_url(query)

        self.assert_json_response(
            response, 422, {'error': MISSING_PARAM_MESSAGE})
        self.get_serving_url.assert_not_called()

    def test_03_missing_bucket_and_image(self):
        self.assert_missing_param_error({})

    def test_04_missing_bucket(self):
        self.assert_missing_param_error({'image': IMAGE})

    def test_05_missing_image(self):
        self.assert_missing_param_error({'bucket': BUCKET})

    def test_06_empty_bucket(self):
        self.assert_missing_param_error({'bucket': '', 'image': IMAGE})

    def test_07_empty_image(self):
        self.assert_missing_param_error({'bucket': BUCKET, 'image': ''})

    def test_08_empty_bucket_and_image(self):
        self.assert_missing_param_error({'bucket': '', 'image': ''})

    # -- C. Google Images API errors ---------------------------------------

    def assert_images_error(self, exception_class, status, message):
        self.get_serving_url.side_effect = exception_class('fixture error')

        response = self.get_image_url({'bucket': BUCKET, 'image': IMAGE})

        self.assert_json_response(response, status, {'error': message})
        body = json.loads(response.get_data(as_text=True))
        self.assertNotIn('image_url', body)
        self.get_serving_url.assert_called_once_with(
            None, filename=EXPECTED_GS_FILENAME)

    def test_09_access_denied_error(self):
        self.assert_images_error(
            self.images.AccessDeniedError, 401, ACCESS_DENIED_MESSAGE)

    def test_10_object_not_found_error(self):
        self.assert_images_error(
            self.images.ObjectNotFoundError, 404, OBJECT_NOT_FOUND_MESSAGE)

    def test_11_transformation_error(self):
        self.assert_images_error(
            self.images.TransformationError, 400, TRANSFORMATION_MESSAGE)

    # -- D. HTTP method -----------------------------------------------------

    def test_12_post_is_not_allowed(self):
        response = self.client.post(
            '/image-url', query_string={'bucket': BUCKET, 'image': IMAGE})

        # Only the status is pinned; Flask's generated error body is not.
        self.assertEqual(response.status_code, 405)
        self.get_serving_url.assert_not_called()

    # -- E. WSGI middleware hookup -----------------------------------------

    def test_13_wsgi_middleware_is_applied(self):
        # Verifies the hookup only, not the real SDK middleware behaviour.
        app = self.main.app

        # wrap_wsgi_app was called exactly once, with Flask's own WSGI callable.
        self.wrap_wsgi_app.assert_called_once()
        args, kwargs = self.wrap_wsgi_app.call_args
        self.assertEqual(kwargs, {})
        self.assertEqual(len(args), 1)
        original_wsgi_app = args[0]
        self.assertIs(original_wsgi_app.__self__, app)
        self.assertIs(original_wsgi_app.__func__, type(app).wsgi_app)

        # The separate wrapper it returned is what app.wsgi_app now is.
        self.assertEqual(len(self.wrap_wsgi_app.wrappers), 1)
        wrapper = self.wrap_wsgi_app.wrappers[0]
        self.assertIsNot(wrapper, original_wsgi_app)
        self.assertIs(app.wsgi_app, wrapper)
        self.assertEqual(wrapper.request_count, 0)

        # A test-client request goes through the wrapper and keeps the contract.
        response = self.get_image_url({})

        self.assertEqual(wrapper.request_count, 1)
        self.assert_json_response(
            response, 422, {'error': MISSING_PARAM_MESSAGE})
        self.get_serving_url.assert_not_called()
        self.wrap_wsgi_app.assert_called_once()


if __name__ == '__main__':
    unittest.main()
