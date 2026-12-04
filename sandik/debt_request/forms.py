"""Borç talebi formları (`CustomFlaskForm`; sayfada ortak `utils/parts/form.html` ile çizilir).

Talep gönderme doğrulaması tek yerdedir (Muhammed istedi, PR #77): sohbet de form görünümü de aynı JSON uçlarına
gider, uçlar isteği `DebtRequestForm` ile okur (Flask-WTF JSON gövdesini de form verisi olarak alır) ve kurallara
uygunluğu `utils.check_request`e sorar. Sohbet adım adım ilerlediği için uçlar alanların bir kısmını doğrular
(`validate_fields`).
"""
from decimal import Decimal, InvalidOperation

from wtforms import DateField, IntegerField, StringField, SubmitField
from wtforms.validators import Length, NumberRange, Optional

from sandik.utils.forms import CustomFlaskForm, input_required_validator

AMOUNT_FORMAT_ERROR = "Tutar yalnızca rakamlardan oluşmalı (ör. 5.000 ya da 5000)."


def parse_amount_text(text):
    """Kullanıcının yazdığı tutarı okur; Türkçe yazımı da anlar. Okunamazsa `None`.

    "5.000" -> 5000 (binlik ayraç), "5.000,50" -> 5000.50, "1,5" -> 1.5, "1500.5" -> 1500.5, "5 000 ₺" -> 5000.
    Muhammed fark etti (PR #77): eskiden "5.000" 5 diye okunuyordu. Noktadan sonra **tam üç rakam** geliyorsa nokta
    binlik ayraçtır. Ekrandaki JS (`parseAmount`) aynı kuralı uygular; biri değişirse diğeri de değişmelidir.
    """
    if text is None:
        return None
    text = str(text).strip().replace(" ", "").replace(" ", "")
    for symbol in ("₺", "$", "€", "TL", "tl", "gr"):
        text = text.replace(symbol, "")
    if not text or not all(ch.isdigit() or ch in ".," for ch in text):
        return None
    if "," in text:  # virgül varsa ondalıktır, noktalar binlik ayraç
        if text.count(",") > 1:
            return None
        text = text.replace(".", "").replace(",", ".")
    elif text.count(".") > 1 or (text.count(".") == 1 and len(text.split(".")[1]) == 3):
        text = text.replace(".", "")
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


class AmountField(StringField):
    """Türkçe yazılmış tutarı `Decimal` olarak okuyan metin alanı.

    Sayı alanı (`type=number`) kullanılmaz: tarayıcı "5.000"ı 5 okuyor, harf yazılınca da değeri boş gönderip
    üyeye hiçbir şey söylemiyordu (PR #77). Okunamayan tutar alan hatası olur.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Ortak `utils/parts/form.html` alanı türünün adına göre çizer; bu alan bir metin kutusudur
        self.type = "StringField"

    def process_formdata(self, valuelist):
        self.data = None
        if valuelist and str(valuelist[0]).strip():
            self.data = parse_amount_text(valuelist[0])
            if self.data is None:
                raise ValueError(AMOUNT_FORMAT_ERROR)

    def _value(self):
        return self.raw_data[0] if self.raw_data else ("" if self.data is None else str(self.data))


class DebtRequestForm(CustomFlaskForm):
    amount = AmountField(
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

    def validate_fields(self, *names):
        """Yalnızca verilen alanları doğrular; hata metinlerinin listesini döndürür (boşsa geçerli)."""
        errors = []
        for name in names:
            field = self[name]
            if not field.validate(self):
                errors += [e if e.endswith(".") else e + "." for e in field.errors]
        return errors


class RejectDebtRequestForm(CustomFlaskForm):
    reason = StringField(
        label="Sebep",
        validators=[Optional(), Length(max=300, message="Sebep en fazla 300 karakter olabilir.")],
        render_kw={"maxlength": 300, "placeholder": "İsteğe bağlı; üyeye gösterilir"},
    )
    submit = SubmitField(label="Reddet")

    def __init__(self, request_id, *args, **kwargs):
        super().__init__(form_title="Talebi reddet", form_id=f"reject-form-{request_id}", *args, **kwargs)
