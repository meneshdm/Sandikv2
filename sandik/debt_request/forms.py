"""Borç talebi formları (`CustomFlaskForm`, ortak `utils/parts/form.html` ile çizilir).

Kurallara uygunluk (limit, taksit, tarih) formda değil `utils.check_request`te denetlenir: aynı kurallar sohbet
ekranının JSON uçlarında da geçerlidir, iki yerde ayrı yazılmasın diye.
"""
from wtforms import BooleanField, DateField, IntegerField, StringField, SubmitField
from wtforms.validators import Length, NumberRange, Optional, ValidationError

from sandik.debt_request import utils
from sandik.utils.forms import CustomFlaskForm, input_required_validator


class DebtRequestForm(CustomFlaskForm):
    # Sayı alanı (`type=number`) değil metin: "5.000" gibi Türkçe yazım tarayıcıda 5 diye okunuyordu (PR #77).
    # Tutar `utils.parse_amount_text` ile okunur; telefonda rakam klavyesi `inputmode=decimal` ile açılır.
    amount = StringField(
        label="Ne kadar lazım?",
        validators=[input_required_validator("Tutar")],
        render_kw={"inputmode": "decimal", "autocomplete": "off", "placeholder": "Ör. 5.000"},
    )
    needed_date = DateField(
        label="Ne zamana lazım?",
        validators=[input_required_validator("Tarih")],
    )
    number_of_installment = IntegerField(
        label="Kaç taksit?",
        validators=[input_required_validator("Taksit sayısı"),
                    NumberRange(min=1, message="Taksit sayısı en az 1 olmalı.")],
        render_kw={"min": 1, "inputmode": "numeric"},
    )
    note = StringField(
        label="Yöneticiye not",
        validators=[Optional(), Length(max=300, message="Not en fazla 300 karakter olabilir.")],
        render_kw={"maxlength": 300, "placeholder": "İsteğe bağlı, ör. kira için"},
    )
    submit = SubmitField(label="Talebi gönder")

    def __init__(self, form_title="Borç talebi", *args, **kwargs):
        super().__init__(form_title=form_title, form_id="debt-request-form", *args, **kwargs)

    def validate_amount(self, field):
        if utils.parse_amount_text(field.data) is None:
            raise ValidationError("Tutar yalnızca rakamlardan oluşmalı (ör. 5.000 ya da 5000).")

    def amount_value(self):
        return utils.parse_amount_text(self.amount.data)


class DebtRequestSettingsForm(CustomFlaskForm):
    # Alan adı `Sandik` sütunuyla aynıdır (CLAUDE.md: form alan adları entity sütun adlarıyla birebir aynı olmalı)
    is_debt_request_enabled = BooleanField(label="Üyeler sitede borç talebi gönderebilsin")
    submit = SubmitField(label="Kaydet")

    def __init__(self, form_title="Ayarlar", *args, **kwargs):
        super().__init__(form_title=form_title, form_id="debt-request-settings-form", *args, **kwargs)


class RejectDebtRequestForm(CustomFlaskForm):
    reason = StringField(
        label="Sebep",
        validators=[Optional(), Length(max=300, message="Sebep en fazla 300 karakter olabilir.")],
        render_kw={"maxlength": 300, "placeholder": "İsteğe bağlı; üyeye gösterilir"},
    )
    submit = SubmitField(label="Reddet")

    def __init__(self, request_id, *args, **kwargs):
        super().__init__(form_title="Talebi reddet", form_id=f"reject-form-{request_id}", *args, **kwargs)
