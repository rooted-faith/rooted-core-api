"""
Content bounded context DI container.
"""

from dependency_injector import containers, providers

from portal.application.content.file_service import FileService
from portal.application.content.legal_document_service import LegalDocumentService
from portal.config import settings
from portal.infrastructure.cache.file_cache import FileCache
from portal.infrastructure.persistence.repositories.content.file_repository import FileRepository
from portal.infrastructure.persistence.repositories.content.legal_document_repository import LegalDocumentRepository
from portal.infrastructure.storage.azure_blob_storage import AzureBlobStorage
from portal.infrastructure.storage.r2_storage import R2Storage


class ContentContainer(containers.DeclarativeContainer):
    """Content file admin services and repositories."""

    core = providers.DependenciesContainer()
    rbac_audit_service = providers.Dependency()

    file_repository = providers.Factory(FileRepository, session=core.request_session)
    file_cache = providers.Factory(FileCache, redis_client=core.redis_client)
    file_storage = providers.Selector(lambda: settings.STORAGE_BACKEND, azure_blob=providers.Factory(AzureBlobStorage), r2=providers.Singleton(R2Storage))
    feedback_storage = providers.Singleton(R2Storage, feedback=True)
    file_service = providers.Factory(
        FileService,
        file_repository=file_repository,
        file_storage=file_storage,
        file_cache=file_cache,
        rbac_audit_service=rbac_audit_service,
        feedback_storage=feedback_storage.provider,
    )

    legal_document_repository = providers.Factory(LegalDocumentRepository, session=core.request_session)
    legal_document_service = providers.Factory(LegalDocumentService, legal_document_repository=legal_document_repository)
