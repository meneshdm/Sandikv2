from flask import Blueprint, current_app, flash, request, redirect, render_template, url_for, g, make_response
from flask_login import login_user, login_required, logout_user, current_user

from sandik.auth import db, forms, login_limit, password_reset, utils
from sandik.auth.exceptions import RegisterException, EmailAlreadyExist, AuthException
from sandik.auth.requirement import admin_required, web_user_required
from sandik.auth.utils import Notification
from sandik.utils import LayoutPI, get_next_url, safe_referrer
from sandik.utils.forms import flask_form_to_dict, FormPI

auth_page_bp = Blueprint(
    'auth_page_bp', __name__,
    template_folder='templates', static_folder='static', static_url_path='assets_auth'
)


@auth_page_bp.route('/kayit', methods=['GET', 'POST'])
def register_page():
    if current_user.is_authenticated:
        return redirect(url_for("general_page_bp.index_page"))

    form = forms.RegisterForm()

    if form.validate_on_submit():
        if form.password.data != form.password_verification.data:
            flash(u"Parolalar eşleşmiyor", 'danger')
        else:
            try:
                form_data = flask_form_to_dict(request_form=request.form, allowed=form, exclude=['password_verification'])
                web_user = db.add_web_user(is_active_=True, **form_data)
                Notification.WebUserAuth.send_register_web_user_notification(registered_web_user=web_user)

                flash("Hesap oluşturuldu.", 'success')
                return redirect(url_for("auth_page_bp.login_page"))
            except RegisterException as ex:
                flash(f"{ex}", 'danger')
    return render_template("auth/register_page.html", page_info=FormPI(form=form, title="Kayıt ol"))


@auth_page_bp.route('/giris', methods=['GET', 'POST'])
def login_page():
    if current_user.is_authenticated:
        return redirect(url_for("general_page_bp.index_page"))

    form = forms.LoginForm()

    if form.validate_on_submit():
        # Hatalı deneme sınırı: `auth/login_limit.py` (myilmaz_tr deposundaki uygulamalarla birebir aynı). Kilit
        # mesajı tektir ve kayıtlı olmayan adres de sayılır; mesajdan hesabın varlığı anlaşılmaz.
        email_address = form.email_address.data
        ip = password_reset.client_ip(request)
        if login_limit.is_locked(ip, email_address):
            flash(login_limit.LOCKED, 'danger')
        else:
            web_user = db.get_web_user(email_address=email_address, password=form.password.data)
            if not web_user:  # Kullanıcı yok ya da parola yanlış
                login_limit.record_failure(ip, email_address)
                flash("E-posta adresi veya parola doğru değil", 'danger')
            else:
                login_limit.record_success(ip, email_address)
                if login_user(web_user, remember=bool(form.remember_me.data)):
                    flash("Giriş yapıldı", 'success')
                    next_page = get_next_url(request.args, default_url=url_for("general_page_bp.index_page"))
                    return redirect(next_page)
                else:
                    flash("Kullanıcınız henüz onaylanmamış.", 'danger')
    return render_template("auth/login_page.html", page_info=FormPI(form=form, title="Giriş yap"))


@auth_page_bp.route("/cikis", methods=["POST"])
@login_required
def logout_page():
    logout_user()
    flash("Güvenli çıkış yapıldı", 'success')
    return redirect(url_for("general_page_bp.index_page"))


# --------------------------------------------------------------------------------------
# Parola sıfırlama: kurallar ve metinler ortak modüldedir (auth/password_reset.py; myilmaz_tr deposundaki beş
# uygulamada birebir aynı, yalnızca üstteki ayar bloğu farklı)
# --------------------------------------------------------------------------------------

def _send_reset_email(to_address, subject, html):
    from sandik.bot import email_bot
    email_bot.send_single_html_email(to_address=to_address, subject=subject, html=html)


@auth_page_bp.route("/parola-sifirla", methods=['GET', 'POST'])
def forgotten_password_page():
    if current_user.is_authenticated:
        return redirect(url_for("general_page_bp.index_page"))
    form = forms.ForgottenPasswordForm()
    error = None
    configured = utils.is_email_configured()
    if not configured:
        error, form = password_reset.NOT_CONFIGURED, None
    elif form.validate_on_submit():
        try:
            password_reset.request_reset(
                form.email_address.data, ip=password_reset.client_ip(request), secret_key=current_app.secret_key,
                find_user=lambda email: db.get_web_user(email_address=email), send_email=_send_reset_email,
                make_url=lambda token: url_for("auth_page_bp.password_reset_page", token=token, _external=True))
        except password_reset.ResetError as exception:
            error = str(exception)
        else:
            flash(password_reset.SENT, "success")
            return redirect(url_for("auth_page_bp.login_page"))
    return password_reset.private(make_response(render_template(
        "auth/password_reset_page.html", reset=password_reset, error=error,
        intro=password_reset.INTRO if configured else None,
        page_info=FormPI(title=password_reset.TITLE_REQUEST, form=form))))


@auth_page_bp.route("/parola-sifirla/<string:token>", methods=['GET', 'POST'])
def password_reset_page(token):
    form = forms.PasswordResetForm()
    error = None
    try:
        web_user = password_reset.read_token(token, current_app.secret_key,
                                             get_user=lambda web_user_id: db.get_web_user(id=web_user_id))
    except password_reset.ResetError as exception:
        web_user, form, error = None, None, str(exception)
    if web_user and form.validate_on_submit():
        db.password_reset(web_user=web_user, new_password=form.new_password.data)
        flash(password_reset.DONE, "success")
        return redirect(url_for("auth_page_bp.login_page"))
    return password_reset.private(make_response(render_template(
        "auth/password_reset_page.html", reset=password_reset, error=error, new_reset_link=bool(error),
        page_info=FormPI(title=password_reset.TITLE_RESET, form=form))))


@auth_page_bp.route("/kullanicilar")
@admin_required
def web_users_page():
    g.web_users = db.select_web_users().order_by(lambda wu: wu.name_surname.lower())
    return render_template("auth/web_users_page.html",
                           page_info=LayoutPI(title="Kullanıcı listesi", active_dropdown="web-users"))


@auth_page_bp.route("/kullanici/<int:web_user_id>/onayla", methods=["POST"])
@admin_required
def confirm_web_user_page(web_user_id):
    db.confirm_web_user(web_user_id, updated_by=current_user)
    return redirect(safe_referrer(url_for("auth_page_bp.web_users_page")))


@auth_page_bp.route("/kullanici/<int:web_user_id>/engelle", methods=["POST"])
@admin_required
def block_web_user_page(web_user_id):
    db.block_web_user(web_user_id, updated_by=current_user)
    return redirect(safe_referrer(url_for("auth_page_bp.web_users_page")))


@web_user_required
def update_web_user_page_base(web_user_id):
    form = forms.UpdateWebUserForm()

    if not form.is_submitted():
        form.fill_from_web_user(web_user=g.web_user)
    elif form.validate_on_submit():
        form_data = flask_form_to_dict(request_form=request.form, allowed=form, exclude=["email_address"], with_empty_fields=True)
        try:
            db.update_web_user(web_user=g.web_user, updated_by=current_user, **form_data)
            flash("Kullanıcı bilgileri güncellendi", "success")
        except EmailAlreadyExist as ex:
            flash(f"{ex}", 'danger')
    return render_template("utils/form_layout.html",
                           page_info=FormPI(title="Site kullanıcısını güncelle", form=form,
                                            active_dropdown="web-users"))


@auth_page_bp.route("/kullanici/<int:web_user_id>/guncelle", methods=["GET", "POST"])
@admin_required
def update_web_user_page(web_user_id):
    return update_web_user_page_base(web_user_id=web_user_id)


@auth_page_bp.route("/bilgilerimi-guncelle", methods=["GET", "POST"])
@login_required
def update_profile_page():
    return update_web_user_page_base(web_user_id=current_user.id)


def _reminder_preference_page_base(web_user, title, template):
    """E-posta tercihleri formunun (ödeme hatırlatma günleri, site bildirimleri, yönetici ön hatırlatması) ortak gövdesi.

    İki giriş noktası paylaşır: giriş yapmış kullanıcı (`/tercihlerim`) ve e-postadaki
    jetonlu bağlantı (`/tercih/<token>`). Fark yalnızca kullanıcıya nasıl ulaşıldığı ve
    hangi kabuğun kullanıldığıdır; form ve kaydetme mantığı aynıdır.
    """
    form = forms.ReminderPreferenceForm()
    # Yönetici ön hatırlatması yalnızca işlem girme yetkisi olduğu sandıklar için gösterilir.
    managed_sandiks = web_user.get_managed_sandiks()
    form.set_managed_sandiks(managed_sandiks)
    # Sandık yedeği yalnızca yönetici yetkisi olduğu sandıklar için gösterilir.
    admin_sandiks = web_user.get_admin_sandiks()
    form.set_backup_sandiks(admin_sandiks, web_user.get_sandik_backup_frequencies())

    if form.validate_on_submit():
        month_start_day, next_month_day = form.to_days()
        db.update_reminder_preference(web_user=web_user, updated_by=web_user,
                                      month_start_day=month_start_day, next_month_day=next_month_day)
        if managed_sandiks:
            db.update_manager_reminder_preference(web_user=web_user, updated_by=web_user,
                                                  sandik_ids=form.manager_sandik_ids.data or [])
        if admin_sandiks:
            db.update_sandik_backup_preference(web_user=web_user, updated_by=web_user,
                                               frequencies=form.backup_frequencies_from(request.form))
            form.set_backup_sandiks(admin_sandiks, web_user.get_sandik_backup_frequencies())
        db.update_notification_email_preference(web_user=web_user, updated_by=web_user,
                                                enabled=form.notification_email_enabled.data)
        flash("E-posta tercihleriniz kaydedildi", "success")
        form.fill_from_days(month_start_day=month_start_day, next_month_day=next_month_day)
        form.manager_sandik_ids.data = web_user.get_manager_reminder_sandik_ids()
        form.notification_email_enabled.data = web_user.wants_notification_email()
    elif not form.is_submitted():
        month_start_day, next_month_day = web_user.get_reminder_days()
        form.fill_from_days(month_start_day=month_start_day, next_month_day=next_month_day)
        form.manager_sandik_ids.data = web_user.get_manager_reminder_sandik_ids()
        form.notification_email_enabled.data = web_user.wants_notification_email()

    return render_template(template, page_info=FormPI(title=title, form=form))


# İSİMLENDİRME NOTU — sayfada bugün yalnızca ödeme hatırlatma e-postalarının günü var, bu yüzden
# kullanıcıya görünen etiketler ve fonksiyon adları ("E-posta ... tercihlerim",
# `reminder_preference_*`) e-postaya özeldir. **E-postayla ilgisi olmayan ilk tercih eklendiğinde**
# bunlar "Kullanıcı tercihlerim" / `preference_*` olarak yeniden adlandırılmalıdır; ikisi de
# ucuzdur (etiket metni ve `url_for` çağrıları).
#
# **Adresler bilerek şimdiden genel tutuldu** (`/tercihlerim`, `/tercih/<token>`): bunlar sonradan
# değiştirilemez. `/tercih/<token>` gönderilmiş e-postaların içinde, kullanıcıların posta
# kutusunda süresiz durur; adres değişirse eski e-postalardaki bağlantılar kırılır. Zorunlu
# kalınırsa eski adres kalıcı olarak yenisine yönlendirilmelidir (ikinci bir route + redirect).
@auth_page_bp.route("/tercihlerim", methods=["GET", "POST"])
@login_required
def reminder_preference_page():
    return _reminder_preference_page_base(web_user=current_user, title="E-posta tercihlerim",
                                          template="auth/reminder_preference_page.html")


@auth_page_bp.route("/tercih/<string:token>", methods=["GET", "POST"])
def reminder_preference_by_token_page(token):
    """E-postadaki bağlantı. Giriş yapmayı gerektirmez; jeton tek başına yeterlidir."""
    template = "auth/reminder_preference_by_token_page.html"
    try:
        web_user = utils.get_web_user_from_reminder_preference_token(token=token)
    except AuthException as e:
        flash(f"{e}", "danger")
        return render_template(template, page_info=FormPI(title="E-posta tercihleri", form=None))

    return _reminder_preference_page_base(web_user=web_user, title="E-posta tercihleri",
                                          template=template)


@auth_page_bp.route("/cuzdan-baglantisi", methods=["GET", "POST"])
@login_required
def api_token_page():
    """Cüzdan uygulamasının borç geçmişini okuyabilmesi için kişisel API anahtarı.

    Anahtar yalnızca oluşturulduğu anda bir kez gösterilir (saklanan, özetidir).
    """
    form = forms.ApiTokenForm()
    new_token = None
    if form.validate_on_submit():
        if form.action.data == "create":
            new_token = utils.create_api_token(current_user)
        elif form.action.data == "revoke":
            utils.revoke_api_token(current_user)
            flash("Anahtar silindi; Cüzdan artık borç geçmişinizi okuyamaz.", "success")
            return redirect(url_for("auth_page_bp.api_token_page"))

    response = make_response(render_template(
        "auth/api_token_page.html", page_info=LayoutPI(title="Cüzdan bağlantısı"), form=form,
        new_token=new_token, created_at=utils.api_token_created_at(current_user),
        api_url=url_for("general_api_bp.debt_events_api", _external=True)))
    # Anahtar sayfada bir kez görünür; tarayıcı geçmişinden geri gelmesin
    response.headers["Cache-Control"] = "no-store"
    return response


@auth_page_bp.route("/parola-guncelle", methods=["GET", "POST"])
@login_required
def update_password_page():
    form = forms.UpdatePasswordForm()

    if form.validate_on_submit():
        if form.new_password.data != form.new_password_verification.data:
            flash(u"Parolalar eşleşmiyor!", 'danger')
        elif not db.get_web_user(web_user=current_user, password=form.old_password.data):
            flash(u"Eski parola doğrulanamadı!", 'danger')
        else:
            db.update_web_user(web_user=current_user, updated_by=current_user, password=form.new_password.data)
            flash("Kullanıcı parolası güncellendi", "success")
            next_url = get_next_url(request.args, default_url=url_for("general_page_bp.index_page"))
            return redirect(next_url)

    return render_template("utils/form_layout.html",
                           page_info=FormPI(title="Kullanıcı parolasını güncelle", form=form,
                                            active_dropdown="web-users"))
