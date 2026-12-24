from django.db import transaction
from django.db.models import Q, QuerySet
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError

from app.finance.models import CategorySetup, ExpenseCategory
from app.finance.services.budgets import has_budget_from
from app.finance.services.ledger import today_in
from app.finance.services.recurring import unfinished_plans
from app.identity.models import User
from app.identity.services.locks import lock_user

# The frontend draws these names; add a new one in both places.
CATEGORY_ICONS = (
    "shopping-basket",
    "utensils",
    "coffee",
    "bus",
    "car",
    "fuel",
    "house",
    "lightbulb",
    "wifi",
    "smartphone",
    "heart-pulse",
    "pill",
    "shopping-bag",
    "shirt",
    "gift",
    "clapperboard",
    "gamepad",
    "graduation-cap",
    "baby",
    "paw-print",
    "plane",
    "briefcase",
    "wrench",
    "shapes",
)
STARTER_CATEGORIES = (
    ("Food & groceries", "الطعام والبقالة", "shopping-basket"),
    ("Transport", "المواصلات", "bus"),
    ("Housing & bills", "السكن والفواتير", "house"),
    ("Health", "الصحة", "heart-pulse"),
    ("Shopping", "التسوق", "shopping-bag"),
    ("Entertainment", "الترفيه", "clapperboard"),
    ("Education", "التعليم", "graduation-cap"),
    ("Other", "أخرى", "shapes"),
)


def categories_for(user: User) -> QuerySet[ExpenseCategory]:
    return ExpenseCategory.objects.filter(user=user)


def category_name_contains(search: str, prefix: str = "") -> Q:
    """Match either language; the prefix reaches a category through a related record."""
    return Q(**{f"{prefix}name_en__icontains": search}) | Q(
        **{f"{prefix}name_ar__icontains": search}
    )


@transaction.atomic
def initialize_categories(user: User) -> None:
    """Add the standard categories for a user who asks for them and has none yet."""
    # All category writes share the finance user lock, including first-use setup.
    lock_user(user)
    if CategorySetup.objects.filter(user=user).exists() or categories_for(user).exists():
        return
    ExpenseCategory.objects.bulk_create(
        [
            ExpenseCategory(user=user, name_en=english, name_ar=arabic, icon=icon)
            for english, arabic, icon in STARTER_CATEGORIES
        ]
    )
    CategorySetup.objects.create(user=user)


@transaction.atomic
def save_category(user: User, values: dict, category_id: int | None = None) -> ExpenseCategory:
    lock_user(user)
    category = (
        get_object_or_404(categories_for(user), pk=category_id)
        if category_id is not None
        else ExpenseCategory(user=user)
    )
    if category.archived:
        raise ValidationError({"name_en": ["Restore this category before editing it."]})
    for field in ("name_en", "name_ar"):
        name = values[field]
        if (
            name
            and categories_for(user)
            .filter(**{f"{field}__iexact": name})
            .exclude(pk=category_id)
            .exists()
        ):
            raise ValidationError(
                {field: ["This name is already used, including archived categories."]}
            )
        setattr(category, field, name)
    category.icon = values.get("icon", category.icon)
    category.save()
    return category


def category_archive_blockers(
    user: User, category: ExpenseCategory, timezone: str | None = None
) -> dict:
    this_month = today_in(timezone or user.timezone).replace(day=1)
    return {
        **unfinished_plans(user, category=category),
        "has_budget": has_budget_from(user, category, this_month),
    }


@transaction.atomic
def archive_category(
    user: User, category_id: int, archived: bool, timezone: str | None = None
) -> ExpenseCategory:
    lock_user(user)
    category = get_object_or_404(categories_for(user), pk=category_id)
    if archived and not category.archived:
        blockers = category_archive_blockers(user, category, timezone)
        errors = {}
        if blockers["plan_count"]:
            errors["plans"] = ["Stop this category's recurring plans or change their category."]
        if blockers["has_budget"]:
            errors["budget"] = ["Delete this category's current and later budgets first."]
        if errors:
            raise ValidationError(errors)
    category.archived = archived
    category.save(update_fields=["archived"])
    return category
