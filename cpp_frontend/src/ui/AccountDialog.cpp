#include "AccountDialog.h"
#include "../network/ApiClient.h"
#include "../utils/AvatarCache.h"
#include "../utils/Settings.h"

#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QStackedWidget>
#include <QFrame>
#include <QScrollArea>
#include <QJsonArray>
#include <QJsonObject>
#include <QJsonValue>
#include <QStringList>
#include <QFileDialog>
#include <QFile>
#include <QFileInfo>
#include <QStyle>
#include <QByteArray>
#include <QPixmap>
#include <QRegularExpression>
#include <QShowEvent>
#include <QDateTime>
#include <QLayoutItem>

namespace {

QString groupSecret(const QString& secret)
{
    QString out;
    for (int i = 0; i < secret.size(); ++i) {
        if (i > 0 && i % 4 == 0) out += ' ';
        out += secret[i];
    }
    return out;
}

// The setup key is long, static, and easy to confuse with the rotating code.
// Detect it so we can explain instead of just reporting "invalid code".
bool looksLikeSetupKey(const QString& code)
{
    QString compact = code;
    compact.remove(QRegularExpression("[\\s\\-]"));
    if (compact.size() >= 12) {
        static const QRegularExpression base32("^[A-Za-z2-7]+$");
        if (base32.match(compact).hasMatch()) return true;
    }
    return compact.contains("otpauth", Qt::CaseInsensitive);
}

// Remove spaces as you type/paste ("123 456" -> "123456")
void stripSpaces(QLineEdit* edit)
{
    const QString text = edit->text();
    if (!text.contains(' ')) return;
    const int pos = edit->cursorPosition();
    QString cleaned = text;
    cleaned.remove(' ');
    edit->setText(cleaned);
    edit->setCursorPosition(qMin(pos, cleaned.size()));
}

QString prettyStamp(const QString& iso)
{
    QDateTime dt = QDateTime::fromString(iso, Qt::ISODate);
    if (!dt.isValid()) return QString();
    return dt.toLocalTime().toString("yyyy-MM-dd HH:mm");
}

} // namespace

AccountDialog::AccountDialog(ApiClient* api, const QString& username, QWidget* parent)
    : QDialog(parent), m_api(api), m_username(username),
      m_trustedToken(Settings::instance().trustedToken(username))
{
    setObjectName("accountDialog");
    setWindowTitle("Account Settings");
    setMinimumWidth(440);
    resize(470, 640);

    QVBoxLayout* root = new QVBoxLayout(this);
    root->setContentsMargins(24, 22, 24, 20);
    root->setSpacing(10);

    QLabel* title = new QLabel("Account Settings");
    title->setObjectName("dialogTitle");
    root->addWidget(title);

    QLabel* subtitle = new QLabel("Signed in as " + username);
    subtitle->setObjectName("dialogSubtitle");
    root->addWidget(subtitle);

    QFrame* divider = new QFrame();
    divider->setObjectName("divider");
    divider->setFixedHeight(1);
    root->addWidget(divider);
    root->addSpacing(6);

    // ---- Profile picture ----
    QHBoxLayout* avatarRow = new QHBoxLayout();
    avatarRow->setSpacing(12);
    m_avatarPreview = new QLabel();
    m_avatarPreview->setFixedSize(56, 56);
    avatarRow->addWidget(m_avatarPreview);

    QVBoxLayout* avatarCol = new QVBoxLayout();
    avatarCol->setSpacing(4);
    QLabel* avatarTitle = new QLabel("Profile picture");
    avatarTitle->setObjectName("sectionTitle");
    avatarCol->addWidget(avatarTitle);
    QPushButton* uploadBtn = new QPushButton("Upload a picture (PNG / JPG)");
    uploadBtn->setObjectName("ghostBtn");
    uploadBtn->setCursor(Qt::PointingHandCursor);
    connect(uploadBtn, &QPushButton::clicked, this, &AccountDialog::onUploadAvatarClicked);
    avatarCol->addWidget(uploadBtn);
    avatarRow->addLayout(avatarCol, 1);
    root->addLayout(avatarRow);
    root->addSpacing(6);

    // ---- Section header ----
    QHBoxLayout* secRow = new QHBoxLayout();
    secRow->setSpacing(8);
    QLabel* secTitle = new QLabel("Two-factor authentication");
    secTitle->setObjectName("sectionTitle");
    secRow->addWidget(secTitle);
    m_badge = new QLabel("DISABLED");
    m_badge->setObjectName("badgeOff");
    secRow->addWidget(m_badge);
    secRow->addStretch();
    QPushButton* deactivateBtn = new QPushButton("Deactivate account…");
    deactivateBtn->setObjectName("dangerBtn");
    deactivateBtn->setCursor(Qt::PointingHandCursor);
    connect(deactivateBtn, &QPushButton::clicked, this, &AccountDialog::deactivateRequested);
    secRow->addWidget(deactivateBtn);
    root->addLayout(secRow);

    // ---- Pages ----
    m_stack = new QStackedWidget();
    root->addWidget(m_stack, 1);

    // Page: main
    m_mainPage = new QWidget();
    {
        QVBoxLayout* lay = new QVBoxLayout(m_mainPage);
        lay->setContentsMargins(0, 0, 0, 0);
        lay->setSpacing(14);

        m_mainDesc = new QLabel();
        m_mainDesc->setObjectName("sectionDesc");
        m_mainDesc->setWordWrap(true);
        m_mainDesc->setText("Add an extra layer of security: after entering your password, "
                            "verify it's really you.");
        lay->addWidget(m_mainDesc);

        m_enableEmailBtn = new QPushButton("📧   Email codes (recommended)");
        m_enableEmailBtn->setObjectName("primaryBtn");
        m_enableEmailBtn->setCursor(Qt::PointingHandCursor);
        m_enableEmailBtn->setMinimumHeight(38);
        m_enableEmailBtn->hide();
        connect(m_enableEmailBtn, &QPushButton::clicked, this, &AccountDialog::onEnableEmailClicked);
        lay->addWidget(m_enableEmailBtn);

        m_enableTotpBtn = new QPushButton("🔐   Authenticator app (phone app needed)");
        m_enableTotpBtn->setObjectName("ghostBtn");
        m_enableTotpBtn->setCursor(Qt::PointingHandCursor);
        m_enableTotpBtn->setMinimumHeight(38);
        m_enableTotpBtn->hide();
        connect(m_enableTotpBtn, &QPushButton::clicked, this, &AccountDialog::onEnableTotpClicked);
        lay->addWidget(m_enableTotpBtn);

        QHBoxLayout* row = new QHBoxLayout();
        row->addStretch();
        m_actionBtn = new QPushButton("Disable 2FA");
        m_actionBtn->setObjectName("dangerBtn");
        m_actionBtn->setCursor(Qt::PointingHandCursor);
        m_actionBtn->hide();
        connect(m_actionBtn, &QPushButton::clicked, this, &AccountDialog::onActionClicked);
        row->addWidget(m_actionBtn);
        lay->addLayout(row);
        lay->addStretch();
    }
    m_stack->addWidget(m_mainPage);

    // Page: setup (QR + code)
    m_setupPage = new QWidget();
    {
        QVBoxLayout* lay = new QVBoxLayout(m_setupPage);
        lay->setContentsMargins(0, 0, 0, 0);
        lay->setSpacing(10);

        QLabel* step1 = new QLabel("1.  Install a free authenticator app on your phone");
        step1->setObjectName("stepTitle");
        lay->addWidget(step1);

        QLabel* appHint = new QLabel(
            "Search the App Store / Play Store for \"Google Authenticator\", "
            "\"Microsoft Authenticator\" or \"Authy\" and install one of them. "
            "Then open the app and tap ➕ → \"Scan QR code\".");
        appHint->setObjectName("sectionDesc");
        appHint->setWordWrap(true);
        lay->addWidget(appHint);

        QLabel* qrNote = new QLabel(
            "⚠  Scan the code below from inside the authenticator app. It is not a website, "
            "so your camera or Chrome cannot open it.");
        qrNote->setObjectName("sectionDesc");
        qrNote->setWordWrap(true);
        lay->addWidget(qrNote);

        m_qrLabel = new QLabel();
        m_qrLabel->setObjectName("qrCode");
        m_qrLabel->setAlignment(Qt::AlignCenter);
        m_qrLabel->setFixedSize(196, 196);
        lay->addWidget(m_qrLabel, 0, Qt::AlignHCenter);

        QLabel* manual = new QLabel("Can't scan? In the app choose ➕ → \"Enter setup key\", then type this (it is NOT the login code):");
        manual->setObjectName("sectionDesc");
        lay->addWidget(manual);

        m_secretLabel = new QLabel("—");
        m_secretLabel->setObjectName("secretKey");
        m_secretLabel->setAlignment(Qt::AlignCenter);
        m_secretLabel->setTextInteractionFlags(Qt::TextSelectableByMouse);
        lay->addWidget(m_secretLabel);

        QLabel* step2 = new QLabel("2.  Enter the 6-digit code the app shows — it rotates every 30 seconds");
        step2->setObjectName("stepTitle");
        lay->addWidget(step2);

        m_codeEdit = new QLineEdit();
        m_codeEdit->setObjectName("codeInput");
        m_codeEdit->setPlaceholderText("000000");
        m_codeEdit->setAlignment(Qt::AlignCenter);
        m_codeEdit->setMaxLength(16); // room for pasted codes like "123 456"
        connect(m_codeEdit, &QLineEdit::textChanged, this, [this](const QString&) {
            stripSpaces(m_codeEdit);
        });
        lay->addWidget(m_codeEdit);

        QHBoxLayout* row = new QHBoxLayout();
        QPushButton* cancel = new QPushButton("Cancel");
        cancel->setObjectName("ghostBtn");
        cancel->setCursor(Qt::PointingHandCursor);
        connect(cancel, &QPushButton::clicked, this, [this]() {
            setPage(m_mainPage);
            loadStatus();
        });
        row->addWidget(cancel);
        row->addStretch();
        QPushButton* verify = new QPushButton("Verify & Enable");
        verify->setObjectName("primaryBtn");
        verify->setCursor(Qt::PointingHandCursor);
        connect(verify, &QPushButton::clicked, this, &AccountDialog::onVerifyClicked);
        row->addWidget(verify);
        lay->addLayout(row);
        lay->addStretch();
    }
    m_stack->addWidget(m_setupPage);

    // Page: email code setup
    m_emailPage = new QWidget();
    {
        QVBoxLayout* lay = new QVBoxLayout(m_emailPage);
        lay->setContentsMargins(0, 0, 0, 0);
        lay->setSpacing(10);

        QLabel* eTitle = new QLabel("Enter the code we sent you");
        eTitle->setObjectName("stepTitle");
        lay->addWidget(eTitle);

        m_emailDesc = new QLabel();
        m_emailDesc->setObjectName("sectionDesc");
        m_emailDesc->setWordWrap(true);
        lay->addWidget(m_emailDesc);

        m_emailDevCode = new QLabel();
        m_emailDevCode->setObjectName("secretKey");
        m_emailDevCode->setAlignment(Qt::AlignCenter);
        m_emailDevCode->setTextInteractionFlags(Qt::TextSelectableByMouse);
        m_emailDevCode->hide();
        lay->addWidget(m_emailDevCode);

        m_emailCode = new QLineEdit();
        m_emailCode->setObjectName("codeInput");
        m_emailCode->setPlaceholderText("000000");
        m_emailCode->setAlignment(Qt::AlignCenter);
        m_emailCode->setMaxLength(16); // room for pasted codes like "123 456"
        connect(m_emailCode, &QLineEdit::textChanged, this, [this](const QString&) {
            stripSpaces(m_emailCode);
        });
        connect(m_emailCode, &QLineEdit::returnPressed, this, &AccountDialog::onEmailVerifyClicked);
        lay->addWidget(m_emailCode);

        QHBoxLayout* row = new QHBoxLayout();
        QPushButton* cancel = new QPushButton("Cancel");
        cancel->setObjectName("ghostBtn");
        cancel->setCursor(Qt::PointingHandCursor);
        connect(cancel, &QPushButton::clicked, this, [this]() {
            setPage(m_mainPage);
            loadStatus();
        });
        row->addWidget(cancel);
        QPushButton* resend = new QPushButton("Resend code");
        resend->setObjectName("linkBtn");
        resend->setCursor(Qt::PointingHandCursor);
        connect(resend, &QPushButton::clicked, this, &AccountDialog::onEmailResendClicked);
        row->addWidget(resend);
        row->addStretch();
        QPushButton* verify = new QPushButton("Verify & Enable");
        verify->setObjectName("primaryBtn");
        verify->setCursor(Qt::PointingHandCursor);
        connect(verify, &QPushButton::clicked, this, &AccountDialog::onEmailVerifyClicked);
        row->addWidget(verify);
        lay->addLayout(row);
        lay->addStretch();
    }
    m_stack->addWidget(m_emailPage);

    // Page: backup codes
    m_backupPage = new QWidget();
    {
        QVBoxLayout* lay = new QVBoxLayout(m_backupPage);
        lay->setContentsMargins(0, 0, 0, 0);
        lay->setSpacing(10);

        QLabel* bTitle = new QLabel("Save your backup codes");
        bTitle->setObjectName("stepTitle");
        lay->addWidget(bTitle);

        QLabel* bDesc = new QLabel(
            "Use one of these instead of your 6-digit app code if you lose access to your phone. "
            "Each code works only once — use a fresh one each time. They won't be shown again, "
            "so save them somewhere safe.");
        bDesc->setObjectName("sectionDesc");
        bDesc->setWordWrap(true);
        lay->addWidget(bDesc);

        m_backupLabel = new QLabel();
        m_backupLabel->setObjectName("backupCodes");
        m_backupLabel->setAlignment(Qt::AlignCenter);
        m_backupLabel->setTextInteractionFlags(Qt::TextSelectableByMouse);
        lay->addWidget(m_backupLabel);

        QHBoxLayout* row = new QHBoxLayout();
        row->addStretch();
        QPushButton* done = new QPushButton("I've saved my codes");
        done->setObjectName("primaryBtn");
        done->setCursor(Qt::PointingHandCursor);
        connect(done, &QPushButton::clicked, this, [this]() {
            setPage(m_mainPage);
            loadStatus();
        });
        row->addWidget(done);
        lay->addLayout(row);
        lay->addStretch();
    }
    m_stack->addWidget(m_backupPage);

    // Page: disable
    m_disablePage = new QWidget();
    {
        QVBoxLayout* lay = new QVBoxLayout(m_disablePage);
        lay->setContentsMargins(0, 0, 0, 0);
        lay->setSpacing(10);

        QLabel* dTitle = new QLabel("Turn off two-factor authentication");
        dTitle->setObjectName("stepTitle");
        lay->addWidget(dTitle);

        QLabel* dDesc = new QLabel(
            "Enter a code from your authenticator app (or one of your backup codes) to confirm.");
        dDesc->setObjectName("sectionDesc");
        dDesc->setWordWrap(true);
        lay->addWidget(dDesc);

        m_disableCode = new QLineEdit();
        m_disableCode->setObjectName("codeInput");
        m_disableCode->setPlaceholderText("6-digit code or backup code");
        m_disableCode->setAlignment(Qt::AlignCenter);
        m_disableCode->setMaxLength(16);
        connect(m_disableCode, &QLineEdit::textChanged, this, [this](const QString&) {
            stripSpaces(m_disableCode);
        });
        lay->addWidget(m_disableCode);

        QHBoxLayout* row = new QHBoxLayout();
        QPushButton* cancel = new QPushButton("Cancel");
        cancel->setObjectName("ghostBtn");
        cancel->setCursor(Qt::PointingHandCursor);
        connect(cancel, &QPushButton::clicked, this, [this]() {
            setPage(m_mainPage);
            loadStatus();
        });
        row->addWidget(cancel);
        row->addStretch();
        QPushButton* confirm = new QPushButton("Turn off 2FA");
        confirm->setObjectName("dangerBtn");
        confirm->setCursor(Qt::PointingHandCursor);
        connect(confirm, &QPushButton::clicked, this, &AccountDialog::onDisableClicked);
        row->addWidget(confirm);
        lay->addLayout(row);
        lay->addStretch();
    }
    m_stack->addWidget(m_disablePage);

    // ---- Remembered devices ("remember me") ----
    QFrame* devDivider = new QFrame();
    devDivider->setObjectName("divider");
    devDivider->setFixedHeight(1);
    root->addWidget(devDivider);
    root->addSpacing(4);

    QHBoxLayout* devHead = new QHBoxLayout();
    QLabel* devTitle = new QLabel("Remembered devices");
    devTitle->setObjectName("sectionTitle");
    devHead->addWidget(devTitle);
    devHead->addStretch();
    QPushButton* signOutOthers = new QPushButton("Sign out all others");
    signOutOthers->setObjectName("ghostBtn");
    signOutOthers->setCursor(Qt::PointingHandCursor);
    connect(signOutOthers, &QPushButton::clicked, this, [this]() {
        m_api->revokeAllDevices(true, m_trustedToken, [this](const QJsonObject&, const QString& error) {
            if (!error.isEmpty()) {
                showError(error);
                return;
            }
            clearError();
            loadDevices();
        });
    });
    devHead->addWidget(signOutOthers);
    root->addLayout(devHead);

    QLabel* devDesc = new QLabel(
        "Devices where you ticked \"Remember me\" skip the 6-digit code at login. "
        "Forget one and it will be asked again.");
    devDesc->setObjectName("sectionDesc");
    devDesc->setWordWrap(true);
    root->addWidget(devDesc);

    QScrollArea* devScroll = new QScrollArea();
    devScroll->setWidgetResizable(true);
    devScroll->setMaximumHeight(140);
    devScroll->setFrameShape(QFrame::NoFrame);
    devScroll->setStyleSheet("QScrollArea { background: transparent; }");
    QWidget* devHost = new QWidget();
    devHost->setStyleSheet("background: transparent;");
    m_devicesLayout = new QVBoxLayout(devHost);
    m_devicesLayout->setContentsMargins(0, 0, 0, 0);
    m_devicesLayout->setSpacing(6);
    devScroll->setWidget(devHost);
    root->addWidget(devScroll);
    rebuildDevices(QJsonArray());

    // ---- Error + footer ----
    m_error = new QLabel();
    m_error->setObjectName("error");
    m_error->setWordWrap(true);
    m_error->hide();
    root->addWidget(m_error);

    QHBoxLayout* footRow = new QHBoxLayout();
    footRow->addStretch();
    QPushButton* closeBtn = new QPushButton("Close");
    closeBtn->setObjectName("ghostBtn");
    closeBtn->setCursor(Qt::PointingHandCursor);
    connect(closeBtn, &QPushButton::clicked, this, &QDialog::accept);
    footRow->addWidget(closeBtn);
    root->addLayout(footRow);

    loadStatus();
    loadAvatar();
}

void AccountDialog::loadAvatar()
{
    m_api->getCurrentUser([this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) return;
        const QString url = resp["avatar_url"].toString();
        m_currentAvatarUrl = url;
        if (!url.isEmpty()) {
            AvatarCache::instance().applyCircle(m_avatarPreview, url, 56);
        }
    });
}

void AccountDialog::onUploadAvatarClicked()
{
    clearError();
    const QString path = QFileDialog::getOpenFileName(this, "Choose a profile picture", QString(),
        "Images (*.png *.jpg *.jpeg)");
    if (path.isEmpty()) return;

    QFile file(path);
    if (!file.open(QIODevice::ReadOnly)) {
        showError("Could not read that file.");
        return;
    }
    const QByteArray data = file.readAll();
    file.close();
    if (data.isEmpty()) { showError("That file is empty."); return; }
    if (data.size() > 8 * 1024 * 1024) { showError("Please pick an image smaller than 8 MB."); return; }

    const QString fileName = QFileInfo(path).fileName();
    m_api->uploadAvatar(data, fileName, [this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) { showError(error); return; }
        const QString url = resp["avatar_url"].toString();
        if (url.isEmpty()) return;
        // Re-uploading keeps the same URL, so drop the cached copies to make
        // the new picture show everywhere.
        if (!m_currentAvatarUrl.isEmpty()) AvatarCache::instance().invalidate(m_currentAvatarUrl);
        AvatarCache::instance().invalidate(url);
        m_currentAvatarUrl = url;
        AvatarCache::instance().applyCircle(m_avatarPreview, url, 56);
    });
}

void AccountDialog::showEvent(QShowEvent* event)
{
    QDialog::showEvent(event);
    loadDevices();
}

void AccountDialog::loadDevices()
{
    m_api->getDevices(m_trustedToken, [this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) return;  // keep whatever list is on screen
        rebuildDevices(resp["devices"].toArray());
    });
}

void AccountDialog::rebuildDevices(const QJsonArray& devices)
{
    while (QLayoutItem* item = m_devicesLayout->takeAt(0)) {
        if (item->widget()) item->widget()->deleteLater();
        delete item;
    }

    if (devices.isEmpty()) {
        QLabel* empty = new QLabel("No remembered devices — 2FA will be asked at every login.");
        empty->setObjectName("sectionDesc");
        empty->setWordWrap(true);
        m_devicesLayout->addWidget(empty);
        m_devicesLayout->addStretch();
        return;
    }

    for (const QJsonValue& v : devices) {
        const QJsonObject dev = v.toObject();
        const bool isCurrent = dev["is_current"].toBool();

        QFrame* row = new QFrame();
        row->setStyleSheet("QFrame { background: #2b2d31; border: 1px solid #3a3c42; border-radius: 6px; }");

        QHBoxLayout* rowLay = new QHBoxLayout(row);
        rowLay->setContentsMargins(10, 8, 10, 8);
        rowLay->setSpacing(8);

        QVBoxLayout* col = new QVBoxLayout();
        col->setSpacing(1);

        QString name = dev["name"].toString();
        if (name.isEmpty()) name = "Unknown device";
        if (isCurrent) name += "  ·  This device";
        QLabel* nameLabel = new QLabel(name);
        nameLabel->setStyleSheet("color: #f2f3f5; font-weight: 600; background: transparent; border: none;");
        col->addWidget(nameLabel);

        QStringList metaParts;
        const QString last = prettyStamp(dev["last_used_at"].toString());
        if (!last.isEmpty()) metaParts << "last used " + last;
        const QString created = prettyStamp(dev["created_at"].toString());
        if (!created.isEmpty()) metaParts << "added " + created;
        const QString expires = prettyStamp(dev["expires_at"].toString());
        if (!expires.isEmpty()) metaParts << "expires " + expires;
        QLabel* meta = new QLabel(metaParts.join(" · "));
        meta->setStyleSheet("color: #949ba4; font-size: 11px; background: transparent; border: none;");
        col->addWidget(meta);

        rowLay->addLayout(col, 1);

        const QString id = dev["id"].toString();
        QPushButton* forgetBtn = new QPushButton("Forget");
        forgetBtn->setObjectName("ghostBtn");
        forgetBtn->setCursor(Qt::PointingHandCursor);
        connect(forgetBtn, &QPushButton::clicked, this, [this, id, isCurrent]() {
            m_api->revokeDevice(id, [this, isCurrent](const QJsonObject&, const QString& error) {
                if (!error.isEmpty()) {
                    showError(error);
                    return;
                }
                clearError();
                if (isCurrent) {
                    // This machine just lost its fast-pass: drop the token too.
                    Settings::instance().setTrustedToken(m_username, "");
                    m_trustedToken.clear();
                    emit currentDeviceRevoked();
                }
                loadDevices();
            });
        });
        rowLay->addWidget(forgetBtn);

        m_devicesLayout->addWidget(row);
    }
    m_devicesLayout->addStretch();
}

void AccountDialog::loadStatus()
{
    clearError();
    m_api->get2faStatus([this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) {
            showError(error);
            return;
        }
        m_enabled = resp["enabled"].toBool();
        m_method = resp["method"].toString();
        refreshBadge();

        m_enableEmailBtn->setVisible(!m_enabled);
        m_enableTotpBtn->setVisible(!m_enabled);
        m_actionBtn->setVisible(m_enabled);

        if (!m_enabled) {
            m_mainDesc->setText(
                "Add an extra layer of security. Choose how you want to verify it's you each "
                "time you sign in:");
        } else if (m_method == "email") {
            const QString masked = resp["masked_email"].toString();
            m_mainDesc->setText(QString(
                "Two-factor authentication is on. Each sign-in sends a fresh 6-digit code to %1.")
                .arg(masked));
            m_actionBtn->setText("Disable email codes");
        } else {
            m_mainDesc->setText(
                "Two-factor authentication is on. You'll be asked for a 6-digit code from your "
                "authenticator app each time you sign in. Your backup codes can be used if you "
                "lose access to your device.");
            m_actionBtn->setText("Disable 2FA");
        }
    });
}

void AccountDialog::refreshBadge()
{
    m_badge->setText(m_enabled ? "ENABLED" : "DISABLED");
    m_badge->setObjectName(m_enabled ? "badgeOn" : "badgeOff");
    m_badge->style()->unpolish(m_badge);
    m_badge->style()->polish(m_badge);
}

void AccountDialog::onActionClicked()
{
    // The action button is only shown while 2FA is on — it turns it off.
    clearError();
    if (m_method == "email") {
        m_actionBtn->setEnabled(false);
        m_api->disableEmail2fa([this](const QJsonObject& resp, const QString& error) {
            m_actionBtn->setEnabled(true);
            if (!error.isEmpty()) {
                showError(error);
                return;
            }
            setPage(m_mainPage);
            loadStatus();
        });
        return;
    }

    m_disableCode->clear();
    setPage(m_disablePage);
    m_disableCode->setFocus();
}

void AccountDialog::onEnableTotpClicked()
{
    clearError();
    m_enableTotpBtn->setEnabled(false);

    // Start TOTP setup: fetch secret + QR
    m_api->setup2fa([this](const QJsonObject& resp, const QString& error) {
        m_enableTotpBtn->setEnabled(true);
        if (!error.isEmpty()) {
            showError(error);
            return;
        }
        m_pendingSecret = resp["secret"].toString();
        m_secretLabel->setText(groupSecret(m_pendingSecret));

        QString b64 = resp["qr_png_base64"].toString();
        QPixmap pm;
        if (!b64.isEmpty() && pm.loadFromData(QByteArray::fromBase64(b64.toUtf8()), "PNG")) {
            m_qrLabel->setText("");
            m_qrLabel->setPixmap(pm.scaled(176, 176, Qt::KeepAspectRatio, Qt::SmoothTransformation));
        } else {
            m_qrLabel->setPixmap(QPixmap());
            m_qrLabel->setText("QR unavailable\nenter the key manually");
        }

        m_codeEdit->clear();
        setPage(m_setupPage);
        m_codeEdit->setFocus();
    });
}

void AccountDialog::onEnableEmailClicked()
{
    clearError();
    m_enableEmailBtn->setEnabled(false);
    m_api->startEmail2fa([this](const QJsonObject& resp, const QString& error) {
        m_enableEmailBtn->setEnabled(true);
        if (!error.isEmpty()) {
            showError(error);
            return;
        }
        m_emailCode->clear();
        updateEmailPage(resp);
        setPage(m_emailPage);
        m_emailCode->setFocus();
    });
}

void AccountDialog::updateEmailPage(const QJsonObject& resp)
{
    const QString masked = resp["masked_email"].toString();
    const QString devCode = resp["code_never_expires"].toBool()
        ? resp["dev_code"].toString()
        : QString();
    if (!devCode.isEmpty()) {
        m_emailDesc->setText(
            "Developer test account: use the fixed code below to turn on email codes.");
        m_emailDevCode->setText(devCode);
        m_emailDevCode->show();
    } else if (resp["delivery_failed"].toBool()) {
        m_emailDesc->setText(
            "We couldn't send the email code right now. Try resending, or use an "
            "authenticator app instead.");
        m_emailDevCode->clear();
        m_emailDevCode->hide();
    } else {
        m_emailDesc->setText(QString(
            "We emailed a 6-digit code to %1. It expires in 5 minutes — enter it below to turn "
            "on email codes. Didn't get it? Check the spam folder, or resend.").arg(masked));
        m_emailDevCode->clear();
        m_emailDevCode->hide();
    }
}

void AccountDialog::onEmailVerifyClicked()
{
    const QString code = m_emailCode->text().trimmed();
    if (code.isEmpty()) {
        showError("Enter the 6-digit code from the email");
        return;
    }
    clearError();
    m_api->verifyEmail2fa(code, [this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) {
            showError(error);
            return;
        }
        setPage(m_mainPage);
        loadStatus();
    });
}

void AccountDialog::onEmailResendClicked()
{
    clearError();
    m_api->startEmail2fa([this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) {
            showError(error);
            return;
        }
        m_emailCode->clear();
        updateEmailPage(resp);
        m_emailCode->setFocus();
    });
}

void AccountDialog::onVerifyClicked()
{
    QString code = m_codeEdit->text().trimmed();
    if (code.isEmpty()) {
        showError("Enter the 6-digit code from your authenticator app");
        return;
    }
    if (looksLikeSetupKey(code)) {
        showError("That's the setup key (it never changes). Use it in your authenticator app, "
                  "then enter the current 6-digit code it shows.");
        m_codeEdit->clear();
        m_codeEdit->setFocus();
        return;
    }

    clearError();
    m_api->enable2fa(code, [this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) {
            showError(error);
            return;
        }
        // Show the one-time backup codes
        QStringList codes;
        for (const QJsonValue& v : resp["backup_codes"].toArray()) {
            codes.append(v.toString());
        }
        QStringList lines;
        for (int i = 0; i + 1 < codes.size(); i += 2) {
            lines.append(codes[i] + "     " + codes[i + 1]);
        }
        if (codes.size() % 2 == 1) lines.append(codes.last());
        m_backupLabel->setText(lines.join("\n"));
        m_enabled = true;
        refreshBadge();
        setPage(m_backupPage);
    });
}

void AccountDialog::onDisableClicked()
{
    QString code = m_disableCode->text().trimmed();
    if (code.isEmpty()) {
        showError("Enter a code to confirm");
        return;
    }
    if (looksLikeSetupKey(code)) {
        showError("That's the setup key (it never changes). Enter the current 6-digit code "
                  "from your authenticator app, or a backup code.");
        m_disableCode->clear();
        m_disableCode->setFocus();
        return;
    }

    clearError();
    m_api->disable2fa(code, [this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) {
            showError(error);
            return;
        }
        m_enabled = false;
        refreshBadge();
        setPage(m_mainPage);
        loadStatus();
    });
}

void AccountDialog::setPage(QWidget* page)
{
    clearError();
    m_stack->setCurrentWidget(page);
}

void AccountDialog::showError(const QString& message)
{
    m_error->setText(message);
    m_error->show();
    // Start each retry with a fresh entry (codes rotate every 30 seconds)
    if (m_stack->currentWidget() == m_setupPage) {
        m_codeEdit->clear();
        m_codeEdit->setFocus();
    } else if (m_stack->currentWidget() == m_emailPage) {
        m_emailCode->clear();
        m_emailCode->setFocus();
    } else if (m_stack->currentWidget() == m_disablePage) {
        m_disableCode->clear();
        m_disableCode->setFocus();
    }
}

void AccountDialog::clearError()
{
    m_error->hide();
    m_error->clear();
}
