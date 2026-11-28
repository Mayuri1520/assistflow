import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KBArticle, KBChunk, Organization, Ticket, TicketHistory, User
from app.db.session import dispose_engine, get_session_factory
from core.config import get_settings
from core.logging import configure_logging
from core.security import hash_password, verify_password
from repositories.ai.factory import get_embedding_provider
from repositories.kb_repo import chunk_text

logger = logging.getLogger(__name__)

SEED_PASSWORD = "Passw0rd!"

ACME_KB_ARTICLES = [
    (
        "Refund Policy and Processing Times",
        "Customers are eligible for a full refund within 30 days of purchase. "
        "Refunds for duplicate charges or billing errors are processed within 3 to 5 business days "
        "back to the original payment method.",
    ),
    (
        "Duplicate Charge and Invoice Disputes",
        "If you were charged twice or see an unexpected invoice amount, "
        "check your billing history. Support agents can immediately void pending "
        "duplicate authorizations or issue a refund.",
    ),
    (
        "Shipping Delays and Order Tracking",
        "Standard shipping takes 3 to 7 business days. Expedited delivery arrives "
        "within 2 business days. Use your order number in the tracking portal "
        "to check carrier updates.",
    ),
    (
        "Lost or Damaged Delivery Claims",
        "If a delivery is marked delivered but not received, wait 24 hours and "
        "check with neighbors. Report damaged or missing orders within 14 days "
        "for a free replacement shipment.",
    ),
    (
        "Password Reset and Login Troubleshooting",
        "To reset your password, click Forgot Password on the login page and "
        "follow the email link. Reset links expire after 30 minutes. Clear browser "
        "cookies if login redirects loop.",
    ),
    (
        "Account Lockout and Two-Factor Authentication",
        "Accounts lock for 15 minutes after 5 failed login attempts. "
        "If you lost your 2FA device, verify your identity with backup codes or contact support.",
    ),
    (
        "Application Crash and Error Code Guide",
        "When the app crashes with an unexpected error, update to the latest "
        "client version and clear local cache. Include the error code, OS version, "
        "and steps to reproduce when submitting a technical ticket.",
    ),
    (
        "Mobile App Not Working on Startup",
        "If the mobile application is not working or freezes on launch, force close the app, "
        "check network connectivity, and reinstall if the issue persists.",
    ),
    (
        "Updating Payment Methods and Invoices",
        "You can update your credit card or download PDF invoices from Account Settings "
        "under Billing. Failed payment retries occur automatically every 48 hours.",
    ),
    (
        "Subscription Cancellation and Plan Changes",
        "Subscriptions can be upgraded, downgraded, or canceled anytime before the "
        "next billing cycle. Canceled plans remain active until the end of the "
        "current paid period.",
    ),
]

GLOBEX_KB_ARTICLES = [
    (
        "Globex Billing and Refund Guidelines",
        "Globex offers a 14-day refund window on annual plans. Contact billing "
        "support with your invoice ID for payment reversals or charge inquiries.",
    ),
    (
        "Globex Account Access and SSO Login",
        "Globex workspace users sign in via corporate SSO or email and password. "
        "Contact your Globex workspace admin for password resets or role changes.",
    ),
]


async def _get_or_create_org(session: AsyncSession, slug: str, name: str) -> Organization:
    org = (
        await session.execute(select(Organization).where(Organization.slug == slug))
    ).scalar_one_or_none()
    if org is not None:
        return org
    org = Organization(id=uuid.uuid4(), slug=slug, name=name)
    session.add(org)
    await session.flush()
    return org


async def _get_or_create_user(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    email: str,
    role: str,
    password_hash: str,
) -> User:
    user = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is not None:
        if not verify_password(SEED_PASSWORD, user.password_hash):
            user.password_hash = password_hash
            await session.flush()
        return user
    user = User(
        id=uuid.uuid4(),
        org_id=org_id,
        email=email,
        password_hash=password_hash,
        role=role,
    )
    session.add(user)
    await session.flush()
    return user


async def _ensure_kb_articles(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    admin_id: uuid.UUID,
    articles: list[tuple[str, str]],
) -> None:
    embedder = get_embedding_provider()
    existing_titles = set(
        (await session.execute(select(KBArticle.title).where(KBArticle.org_id == org_id)))
        .scalars()
        .all()
    )
    for title, content in articles:
        if title in existing_titles:
            continue
        chunks = chunk_text(f"{title}\n\n{content}")
        embeddings = await embedder.embed_batch(chunks)
        now = datetime.now(UTC)
        article = KBArticle(
            id=uuid.uuid4(),
            org_id=org_id,
            title=title,
            content=content,
            status="indexed",
            chunk_count=len(chunks),
            created_by=admin_id,
            created_at=now,
            updated_at=now,
        )
        session.add(article)
        await session.flush()
        for idx, (chunk_str, emb) in enumerate(zip(chunks, embeddings, strict=True)):
            session.add(
                KBChunk(
                    id=uuid.uuid4(),
                    org_id=org_id,
                    article_id=article.id,
                    chunk_index=idx,
                    content=chunk_str,
                    embedding=emb,
                    created_at=now,
                )
            )


async def _ensure_sample_tickets(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    customer_id: uuid.UUID,
    samples: list[tuple[str, str]],
) -> None:
    count = (
        await session.execute(select(func.count(Ticket.id)).where(Ticket.org_id == org_id))
    ).scalar_one()
    if count > 0:
        return

    settings = get_settings()
    now = datetime.now(UTC)
    for subject, body in samples:
        ticket = Ticket(
            id=uuid.uuid4(),
            org_id=org_id,
            customer_id=customer_id,
            assignee_id=None,
            subject=subject,
            body=body,
            status="open",
            priority="medium",
            version=1,
            sla_due_at=now + timedelta(seconds=settings.sla_medium_seconds),
            triage_status="pending",
            created_at=now,
            updated_at=now,
        )
        session.add(ticket)
        session.add(
            TicketHistory(
                id=uuid.uuid4(),
                org_id=org_id,
                ticket_id=ticket.id,
                type="ticket.created",
                payload={"customer_id": str(customer_id), "subject": subject},
                created_at=now,
            )
        )


async def run_seed() -> None:
    factory = get_session_factory()
    pw_hash = hash_password(SEED_PASSWORD)

    async with factory() as session:
        acme = await _get_or_create_org(session, "acme", "Acme Corp")
        globex = await _get_or_create_org(session, "globex", "Globex Inc")

        acme_admin = await _get_or_create_user(
            session, org_id=acme.id, email="admin@acme.test", role="admin", password_hash=pw_hash
        )
        for i in range(1, 6):
            await _get_or_create_user(
                session,
                org_id=acme.id,
                email=f"agent{i}@acme.test",
                role="agent",
                password_hash=pw_hash,
            )
        acme_c1 = await _get_or_create_user(
            session,
            org_id=acme.id,
            email="customer1@acme.test",
            role="customer",
            password_hash=pw_hash,
        )
        await _get_or_create_user(
            session,
            org_id=acme.id,
            email="customer2@acme.test",
            role="customer",
            password_hash=pw_hash,
        )

        globex_admin = await _get_or_create_user(
            session,
            org_id=globex.id,
            email="admin@globex.test",
            role="admin",
            password_hash=pw_hash,
        )
        await _get_or_create_user(
            session,
            org_id=globex.id,
            email="agent1@globex.test",
            role="agent",
            password_hash=pw_hash,
        )
        globex_c1 = await _get_or_create_user(
            session,
            org_id=globex.id,
            email="customer1@globex.test",
            role="customer",
            password_hash=pw_hash,
        )

        await _ensure_kb_articles(
            session, org_id=acme.id, admin_id=acme_admin.id, articles=ACME_KB_ARTICLES
        )
        await _ensure_kb_articles(
            session, org_id=globex.id, admin_id=globex_admin.id, articles=GLOBEX_KB_ARTICLES
        )

        await _ensure_sample_tickets(
            session,
            org_id=acme.id,
            customer_id=acme_c1.id,
            samples=[
                (
                    "Charged twice on invoice",
                    "I was charged twice for my monthly subscription. Please refund.",
                ),
                ("App crash on startup", "The desktop app crashes immediately after login."),
                ("Order delivery delayed", "My shipping order has not arrived after 10 days."),
            ],
        )
        await _ensure_sample_tickets(
            session,
            org_id=globex.id,
            customer_id=globex_c1.id,
            samples=[
                ("Cannot login with SSO", "My Globex account password reset is not working."),
            ],
        )

        await session.commit()
    logger.info("Database seed completed idempotently")


async def main() -> None:
    settings = get_settings()
    configure_logging(service_name="seed", level=settings.log_level)
    try:
        await run_seed()
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
