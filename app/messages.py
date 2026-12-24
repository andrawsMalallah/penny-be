"""Arabic versions of Penny's own messages; Django and DRF already translate theirs.

Code raises the English text. It is swapped here only when the page asked for Arabic, so
a new message needs just one more line below (a test fails when that line is missing).
"""

from django.utils.translation import get_language

NOT_FOUND_MESSAGE = "This item was not found. Refresh the page."

ARABIC_MESSAGES = {
    # Shared
    NOT_FOUND_MESSAGE: "لم يُعثر على هذا العنصر. حدّث الصفحة.",
    "Refresh the page and try again.": "حدّث الصفحة وحاول مرة أخرى.",
    "Invalid page.": "الصفحة غير صحيحة.",
    "Unsupported field.": "حقل غير مدعوم.",
    "Unsupported settings field.": "حقل إعدادات غير مدعوم.",
    "Choose true, false or all.": "اختر نعم أو لا أو الكل.",
    "Use at most 100 characters.": "استخدم 100 حرف كحد أقصى.",
    "Choose a valid device timezone.": "اختر منطقة زمنية صحيحة.",
    # Sign-in, codes and profile
    "Email or password is incorrect.": "البريد الإلكتروني أو كلمة المرور غير صحيحة.",
    "Too many sign-in attempts. Please try again in 15 minutes.": (
        "محاولات تسجيل دخول كثيرة. حاول مرة أخرى بعد 15 دقيقة."
    ),
    "Too many security attempts. Try again in 15 minutes.": (
        "محاولات كثيرة. حاول مرة أخرى بعد 15 دقيقة."
    ),
    "You have asked for too many codes. Please try again in an hour.": (
        "طلبت رموزاً كثيرة. حاول مرة أخرى بعد ساعة."
    ),
    "Verification is temporarily unavailable. Please try again shortly.": (
        "التحقق غير متاح مؤقتاً. حاول مرة أخرى بعد قليل."
    ),
    "Verify your email before using your workspace.": "أكّد بريدك الإلكتروني قبل استخدام حسابك.",
    "This code is invalid or expired. Request a new code and try again.": (
        "الرمز غير صحيح أو منتهي الصلاحية. اطلب رمزاً جديداً وحاول مرة أخرى."
    ),
    "This sign-up is no longer active. Please sign up again.": (
        "انتهت عملية إنشاء الحساب هذه. أنشئ الحساب من جديد."
    ),
    "If this address can be registered, a verification code has been sent.": (
        "إذا كان التسجيل بهذا البريد ممكناً، فقد أُرسل رمز التحقق."
    ),
    "If this address has an eligible account, a password reset code will be sent.": (
        "إذا كان لهذا البريد حساب، فسيُرسل رمز إعادة تعيين كلمة المرور."
    ),
    "This email already has an account. Sign in or reset your password.": (
        "هذا البريد لديه حساب بالفعل. سجّل الدخول أو أعد تعيين كلمة المرور."
    ),
    "This is already your email address.": "هذا هو بريدك الإلكتروني الحالي.",
    "This name is already taken. Choose another name.": "هذا الاسم مستخدم بالفعل. اختر اسماً آخر.",
    "Use at least one letter or number.": "استخدم حرفاً أو رقماً واحداً على الأقل.",
    "Your current password is incorrect.": "كلمة المرور الحالية غير صحيحة.",
    "Choose a password different from your current one.": (
        "اختر كلمة مرور مختلفة عن كلمة المرور الحالية."
    ),
    "Choose a password that is not close to your name or email.": (
        "اختر كلمة مرور لا تشبه اسمك أو بريدك الإلكتروني."
    ),
    # Django has no Arabic version of this one.
    "This password is too short. It must contain at least 12 characters.": (
        "كلمة المرور قصيرة جداً. يجب أن تتكون من 12 حرفاً على الأقل."
    ),
    "Enter a valid security code.": "أدخل رمز أمان صحيحاً.",
    "The code is invalid, expired or already used.": (
        "الرمز غير صحيح أو منتهي الصلاحية أو مستخدم من قبل."
    ),
    "Two-factor authentication is already enabled.": "المصادقة الثنائية مفعّلة بالفعل.",
    "Authenticator verification is temporarily unavailable.": (
        "التحقق عبر تطبيق المصادقة غير متاح مؤقتاً."
    ),
    "A confirmation code has been sent to your email address.": (
        "أُرسل رمز التأكيد إلى بريدك الإلكتروني."
    ),
    "Confirm permanent account deletion.": "أكّد حذف الحساب نهائياً.",
    # Accounts, groups and categories
    "Choose a valid group.": "اختر مجموعة صحيحة.",
    "Choose an active group from your accounts.": "اختر مجموعة نشطة من مجموعاتك.",
    "Choose an active account.": "اختر حساباً نشطاً.",
    "Choose an active account from your accounts.": "اختر حساباً نشطاً من حساباتك.",
    "Choose an active account that belongs to you.": "اختر حساباً نشطاً من حساباتك.",
    "Choose one of your accounts.": "اختر أحد حساباتك.",
    "Choose a different account.": "اختر حساباً مختلفاً.",
    "Choose an active destination account.": "اختر حساباً نشطاً للتحويل إليه.",
    "This name is already used, including archived items.": (
        "هذا الاسم مستخدم بالفعل، وقد يكون ضمن العناصر المؤرشفة."
    ),
    "This name is already used, including archived categories.": (
        "هذا الاسم مستخدم بالفعل، وقد يكون ضمن الفئات المؤرشفة."
    ),
    "Restore this account before editing it.": "استعد هذا الحساب قبل تعديله.",
    "Restore this group before editing it.": "استعد هذه المجموعة قبل تعديلها.",
    "This account is archived. Restore it before changing its records.": (
        "هذا الحساب مؤرشف. استعده قبل تغيير سجلاته."
    ),
    "This record is from before the account's opening date. Move the opening date back first.": (
        "هذا السجل أقدم من تاريخ افتتاح الحساب. قدّم تاريخ الافتتاح إلى ما قبله أولاً."
    ),
    "This account still holds money. Move it to another account first.": (
        "ما زال في هذا الحساب مال. انقله إلى حساب آخر أولاً."
    ),
    "Stop this account's recurring plans or move them to another account.": (
        "أنهِ الخطط المتكررة لهذا الحساب أو انقلها إلى حساب آخر."
    ),
    "Settle this account's open debts or move them to another account.": (
        "سدّد الديون المفتوحة لهذا الحساب أو انقلها إلى حساب آخر."
    ),
    "The opening date cannot be after this account's first entry.": (
        "لا يمكن أن يكون تاريخ الافتتاح بعد أول عملية في هذا الحساب."
    ),
    "Move or archive this group's active accounts first.": (
        "انقل الحسابات النشطة في هذه المجموعة أو أرشفها أولاً."
    ),
    "This account changed. Cancel and refresh Accounts before editing again.": (
        "تغيّر هذا الحساب. ألغِ التعديل وحدّث صفحة الحسابات قبل المحاولة مجدداً."
    ),
    "Refresh the account before editing it.": "حدّث الحساب قبل تعديله.",
    "Enter a positive target or leave it empty.": "أدخل هدفاً أكبر من صفر أو اتركه فارغاً.",
    "Enter at least one category name.": "أدخل اسماً واحداً على الأقل للفئة.",
    "Choose an active category.": "اختر فئة نشطة.",
    "Choose an active expense category.": "اختر فئة مصاريف نشطة.",
    "Restore this category before editing it.": "استعد هذه الفئة قبل تعديلها.",
    "Restore this category before changing its budget.": "استعد هذه الفئة قبل تغيير ميزانيتها.",
    "Stop this category's recurring plans or change their category.": (
        "أنهِ الخطط المتكررة لهذه الفئة أو غيّر فئتها."
    ),
    "Delete this category's current and later budgets first.": (
        "احذف ميزانية هذه الفئة للشهر الحالي والأشهر التالية أولاً."
    ),
    # Amounts, dates and transactions
    "Use a decimal string.": "أدخل رقماً عشرياً صحيحاً.",
    "Use a decimal string with up to two decimal places.": (
        "أدخل مبلغاً صحيحاً بمنزلتين عشريتين كحد أقصى."
    ),
    "Enter a positive amount.": "أدخل مبلغاً أكبر من صفر.",
    "Enter an amount greater than zero.": "أدخل مبلغاً أكبر من صفر.",
    "Choose a valid calendar month.": "اختر شهراً صحيحاً.",
    "Future dates are not allowed.": "لا يُسمح بالتواريخ المستقبلية.",
    "Future transaction dates are not allowed.": "لا يُسمح بتاريخ مستقبلي للعملية.",
    "Choose an end date on or after the start date.": (
        "اختر تاريخ انتهاء يوافق تاريخ البدء أو يليه."
    ),
    "End on or after the start date.": "يجب أن يوافق تاريخ الانتهاء تاريخ البدء أو يليه.",
    "Choose a date on or after the account opening date.": (
        "اختر تاريخاً يوافق تاريخ افتتاح الحساب أو يليه."
    ),
    "Choose a date on or after the account's opening date.": (
        "اختر تاريخاً يوافق تاريخ افتتاح الحساب أو يليه."
    ),
    "Choose a date on or after both accounts' opening dates.": (
        "اختر تاريخاً يوافق تاريخ افتتاح الحسابين أو يليه."
    ),
    "Only expenses require a category.": "الفئة مطلوبة للمصاريف فقط.",
    "Only transfers need a destination.": "حساب الوجهة مطلوب للتحويلات فقط.",
    "Only exchanges have a rate and received amount.": (
        "سعر الصرف والمبلغ المستلم لعمليات تبديل العملات فقط."
    ),
    "Enter the exchange rate.": "أدخل سعر الصرف.",
    "Save an exchange rate in Settings first.": "احفظ سعر صرف في الإعدادات أولاً.",
    "Review the received amount first.": "راجع المبلغ المستلم أولاً.",
    "Review the recalculated exchange amount.": "راجع مبلغ التبديل بعد إعادة حسابه.",
    "The rounded received amount is outside the supported range.": (
        "المبلغ المستلم بعد التقريب خارج الحدود المدعومة."
    ),
    "This change leaves insufficient funds on its date or a later date.": (
        "لا يكفي رصيد الحساب لهذا التغيير في تاريخه أو في تاريخ لاحق."
    ),
    "This change exceeds the supported account balance.": (
        "يتجاوز هذا التغيير الحد المدعوم لرصيد الحساب."
    ),
    "This transaction changed. Refresh Activity before trying again.": (
        "تغيّرت هذه العملية. حدّث صفحة النشاط قبل المحاولة مجدداً."
    ),
    "Manage debt movements in Debts.": "عدّل حركات الديون من قسم الديون.",
    "Activity count changed. Review the export count again.": (
        "تغيّر عدد العمليات. راجع عدد العمليات المصدّرة مرة أخرى."
    ),
    # Debts
    "Choose a person or enter a new name.": "اختر شخصاً أو أدخل اسماً جديداً.",
    "Another person already has this name.": "يوجد شخص آخر بهذا الاسم.",
    "This person has unsettled debts. Settle or delete them first.": (
        "لدى هذا الشخص ديون غير مسدّدة. سدّدها أو احذفها أولاً."
    ),
    "Only new lending/borrowing needs an account.": "الحساب مطلوب للديون الجديدة فقط.",
    "This debt changed. Refresh Debts before trying again.": (
        "تغيّر هذا الدين. حدّث صفحة الديون قبل المحاولة مجدداً."
    ),
    "Remove or correct repayments before reducing the debt below their total.": (
        "احذف دفعات السداد أو صحّحها قبل تقليل الدين إلى أقل من مجموعها."
    ),
    "Remove repayments before changing the debt currency or direction.": (
        "احذف دفعات السداد قبل تغيير عملة الدين أو اتجاهه."
    ),
    "The due date cannot be before the start date.": (
        "لا يمكن أن يكون تاريخ الاستحقاق قبل تاريخ البدء."
    ),
    "The debt date cannot follow its repayments.": (
        "لا يمكن أن يكون تاريخ الدين بعد تاريخ دفعات سداده."
    ),
    "Delete the repayments before deleting this debt.": "احذف دفعات السداد قبل حذف هذا الدين.",
    "Repayment cannot exceed the remaining debt.": (
        "لا يمكن أن تتجاوز دفعة السداد المتبقي من الدين."
    ),
    "Repayment cannot predate the debt.": "لا يمكن أن يسبق تاريخ دفعة السداد تاريخ الدين.",
    # Budgets and reports
    "Enter a positive limit or null.": "أدخل حداً أكبر من صفر أو اتركه فارغاً.",
    "Budgets changed. Cancel, refresh and reopen before saving.": (
        "تغيّرت الميزانيات. ألغِ التعديل وحدّث الصفحة ثم افتحها مجدداً قبل الحفظ."
    ),
    "There is no budget to delete for this month.": "لا توجد ميزانية لحذفها في هذا الشهر.",
    "Dates are only used for custom ranges.": "تُستخدم التواريخ مع النطاق المخصص فقط.",
    "Choose both dates for a custom range.": "اختر تاريخي البدء والانتهاء للنطاق المخصص.",
    "Choose an end date between the start and today.": (
        "اختر تاريخ انتهاء بين تاريخ البدء واليوم."
    ),
    "Choose a later start date.": "اختر تاريخ بدء أحدث.",
    "Choose this month or a past month with a prior month.": "اختر هذا الشهر أو شهراً سابقاً.",
    # Recurring plans
    "This schedule or occurrence changed. Refresh before trying again.": (
        "تغيّرت هذه الخطة أو الموعد. حدّث الصفحة قبل المحاولة مجدداً."
    ),
    "Stop this plan before deleting it.": "أنهِ هذه الخطة قبل حذفها.",
    "Confirm or skip this plan's waiting payments before stopping it.": (
        "أكّد الدفعات المنتظرة لهذه الخطة أو تخطَّها قبل إنهائها."
    ),
    "A recurring payment from before this date is still waiting. "
    "Confirm or skip it first, or choose an earlier date.": (
        "توجد دفعة متكررة مستحقة قبل هذا التاريخ ما زالت بانتظار التأكيد. "
        "أكّدها أو تخطَّها أولاً، أو اختر تاريخاً أقدم."
    ),
    "Stopped schedules cannot be edited.": "لا يمكن تعديل الخطط المنتهية.",
    "Start on or after the account opening date.": (
        "اختر تاريخ بدء يوافق تاريخ افتتاح الحساب أو يليه."
    ),
    "Choose an active account and category for this plan before resuming it.": (
        "اختر حساباً وفئة نشطين لهذه الخطة قبل استئنافها."
    ),
    "Choose a valid state change.": "اختر تغييراً صحيحاً لحالة الخطة.",
    "Choose a due occurrence of this schedule.": "اختر موعداً مستحقاً من هذه الخطة.",
    "Only income and expenses can recur.": "يمكن تكرار الدخل والمصاريف فقط.",
}


def in_page_language(content: object) -> object:
    """Translate every message inside an error response when the page is in Arabic."""
    if get_language() != "ar":
        return content
    if isinstance(content, dict):
        return {field: in_page_language(value) for field, value in content.items()}
    if isinstance(content, list):
        return [in_page_language(value) for value in content]
    if isinstance(content, str):
        return ARABIC_MESSAGES.get(content, content)
    return content
