"""
Extensions to botocore, the HTTP layer used by boto3.
"""

import ssl
import threading


_install_lock = threading.Lock()
_installed = False


def use_system_certificate_store() -> None:
    """
    Configures botocore to verify HTTPS certificates using the OS certificate
    store (via truststore), rather than with the static CA certificate bundle
    that botocore vendors at botocore/cacert.pem.
    
    A custom CA bundle still works if the user specifies one explicitly, via:
    - the $AWS_CA_BUNDLE environment variable or
    - the ca_bundle setting in ~/.aws/config.
    Certificates in a custom bundle are trusted in addition to those in the
    OS certificate store.
    
    Safe to call multiple times and concurrently.
    
    Raises:
    * RuntimeError -- if botocore's internals have changed so that
      it can no longer be configured to use the OS certificate store.
    """
    global _installed
    with _install_lock:
        if _installed:
            return
        
        import botocore
        if botocore.__name__ != 'botocore':
            # Is a fake botocore installed by crystal.tests.util.fake_boto3.
            # It does not make HTTPS connections, so no behavior needs to be changed.
            return
        
        import botocore.httpsession
        import truststore
        
        httpsession = botocore.httpsession
        if not (isinstance(getattr(httpsession, 'SSLContext', None), type) and
                issubclass(httpsession.SSLContext, ssl.SSLContext) and
                callable(getattr(httpsession, 'get_cert_path', None))):
            raise RuntimeError(
                'Unable to configure botocore to use the OS certificate store. '
                'Perhaps botocore was upgraded and changed its internals?')
        
        # Create HTTPS SSLContexts that verify using the OS certificate store.
        # 
        # botocore.httpsession.create_urllib3_context() looks up "SSLContext"
        # in the botocore.httpsession module's globals at call time.
        httpsession.SSLContext = truststore.SSLContext  # type: ignore[attr-defined, misc]
        
        # Don't load botocore/cacert.pem into those SSLContexts.
        # 
        # botocore.httpsession.URLLib3Session._setup_ssl_cert() calls
        # get_cert_path(verify) to locate the CA bundle to load.
        # When verify is True (the default), get_cert_path() returns
        # botocore/cacert.pem. When verify is a str, it is the path
        # to a custom CA bundle which the user specified explicitly.
        original_get_cert_path = httpsession.get_cert_path
        def get_cert_path(verify):
            if verify is True:
                return None
            return original_get_cert_path(verify)
        httpsession.get_cert_path = get_cert_path  # type: ignore[attr-defined]
        
        _installed = True
