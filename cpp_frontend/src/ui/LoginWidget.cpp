#include "LoginWidget.h"
#include "../utils/Settings.h"
#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QLineEdit>
#include <QPushButton>
#include <QLabel>
#include <QCheckBox>
#include <QFrame>
#include <QRegularExpression>

namespace {

// Copy/pasting the long base32 setup key is a common mistake — detect it
// so we can explain that it is NOT the code that goes in this box.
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

} // namespace

LoginWidget::LoginWidget(QWidget *parent)
    : QWidget(parent)
{
    setObjectName("authRoot");
    setAttribute(Qt::WA_StyledBackground, true);

    QVBoxLayout* root = new QVBoxLayout(this);
    root->setContentsMargins(24, 24, 24, 24);
    root->addStretch();

    // ---- Centered card ----
    QFrame* card = new QFrame();
    card->setObjectName("authCard");
    card->setFixedWidth(400);
    QVBoxLayout* cardLay = new QVBoxLayout(card);
    cardLay->setContentsMargins(36, 34, 36, 28);
    cardLay->setSpacing(10);

    // Brand
    QHBoxLayout* brandRow = new QHBoxLayout();
    brandRow->setSpacing(8);
    brandRow->addStretch();
    QLabel* brandIcon = new QLabel("💬");
    brandIcon->setObjectName("brandIcon");
    brandRow->addWidget(brandIcon);
    QLabel* brandName = new QLabel("ChatApp");
    brandName->setObjectName("brandName");
    brandRow->addWidget(brandName);
    brandRow->addStretch();
    cardLay->addLayout(brandRow);

    m_subtitle = new QLabel("Sign in to continue");
    m_subtitle->setObjectName("subtitle");
    m_subtitle->setAlignment(Qt::AlignCenter);
    cardLay->addWidget(m_subtitle);

    cardLay->addSpacing(16);

    m_usernameEdit = new QLineEdit();
    m_usernameEdit->setPlaceholderText("Username");
    m_usernameEdit->setObjectName("authInput");
    cardLay->addWidget(m_usernameEdit);

    m_passwordEdit = new QLineEdit();
    m_passwordEdit->setPlaceholderText("Password");
    m_passwordEdit->setEchoMode(QLineEdit::Password);
    m_passwordEdit->setObjectName("authInput");
    cardLay->addWidget(m_passwordEdit);

    // ---- 2FA panel (shown when the server asks for a code) ----
    m_tfaPanel = new QFrame();
    m_tfaPanel->setObjectName("tfaPanel");
    QVBoxLayout* tfaLay = new QVBoxLayout(m_tfaPanel);
    tfaLay->setContentsMargins(14, 12, 14, 12);
    tfaLay->setSpacing(8);

    m_tfaTitle = new QLabel("🔐 Two-factor authentication");
    m_tfaTitle->setObjectName("tfaTitle");
    tfaLay->addWidget(m_tfaTitle);

    m_codeEdit = new QLineEdit();
    m_codeEdit->setObjectName("codeInput");
    m_codeEdit->setPlaceholderText("6-digit code or backup code");
    m_codeEdit->setAlignment(Qt::AlignCenter);
    m_codeEdit->setMaxLength(16); // 6-digit TOTP or 9-char backup code (room for spaces)
    connect(m_codeEdit, &QLineEdit::textChanged, this, [this](const QString& text) {
        if (!text.contains(' ')) return; // codes are often copied as "123 456"
        const int pos = m_codeEdit->cursorPosition();
        QString cleaned = text;
        cleaned.remove(' ');
        m_codeEdit->setText(cleaned);
        m_codeEdit->setCursorPosition(qMin(pos, cleaned.size()));
    });
    tfaLay->addWidget(m_codeEdit);

    m_tfaHint = new QLabel("Enter the code from your authenticator app, or a backup code.");
    m_tfaHint->setObjectName("tfaHint");
    m_tfaHint->setWordWrap(true);
    tfaLay->addWidget(m_tfaHint);

    m_tfaDevCode = new QLabel();
    m_tfaDevCode->setObjectName("tfaDevCode");
    m_tfaDevCode->setAlignment(Qt::AlignCenter);
    m_tfaDevCode->setTextInteractionFlags(Qt::TextSelectableByMouse);
    m_tfaDevCode->hide();
    tfaLay->addWidget(m_tfaDevCode);

    QHBoxLayout* tfaFoot = new QHBoxLayout();
    tfaFoot->setSpacing(12);
    m_tfaResend = new QPushButton("Resend code");
    m_tfaResend->setObjectName("linkBtn");
    m_tfaResend->setCursor(Qt::PointingHandCursor);
    m_tfaResend->hide();
    connect(m_tfaResend, &QPushButton::clicked, this, &LoginWidget::twoFactorResendRequested);
    tfaFoot->addWidget(m_tfaResend);
    tfaFoot->addStretch();
    QPushButton* tfaBack = new QPushButton("← Back to sign in");
    tfaBack->setObjectName("linkBtn");
    tfaBack->setCursor(Qt::PointingHandCursor);
    connect(tfaBack, &QPushButton::clicked, this, &LoginWidget::twoFactorCancelled);
    tfaFoot->addWidget(tfaBack);
    tfaLay->addLayout(tfaFoot);

    m_tfaPanel->hide();
    cardLay->addWidget(m_tfaPanel);

    // Options
    QHBoxLayout* optsRow = new QHBoxLayout();
    m_rememberCheck = new QCheckBox("Remember me");
    optsRow->addWidget(m_rememberCheck);
    optsRow->addStretch();
    m_trustedHint = new QLabel("🔓 Remembered device — no code needed");
    m_trustedHint->setObjectName("trustedHint");
    m_trustedHint->setToolTip("This machine will skip the 2FA step for this account.");
    m_trustedHint->hide();
    optsRow->addWidget(m_trustedHint);
    cardLay->addLayout(optsRow);

    m_errorLabel = new QLabel();
    m_errorLabel->setObjectName("error");
    m_errorLabel->setAlignment(Qt::AlignCenter);
    m_errorLabel->setWordWrap(true);
    m_errorLabel->hide();
    cardLay->addWidget(m_errorLabel);

    m_loginBtn = new QPushButton("Sign In");
    m_loginBtn->setObjectName("primaryBtn");
    m_loginBtn->setCursor(Qt::PointingHandCursor);
    cardLay->addWidget(m_loginBtn);

    m_loadingLabel = new QLabel("Connecting...");
    m_loadingLabel->setObjectName("loading");
    m_loadingLabel->setAlignment(Qt::AlignCenter);
    m_loadingLabel->hide();
    cardLay->addWidget(m_loadingLabel);

    // Footer
    m_footerRow = new QWidget();
    QHBoxLayout* footLay = new QHBoxLayout(m_footerRow);
    footLay->setContentsMargins(0, 8, 0, 0);
    footLay->setSpacing(4);
    QLabel* footText = new QLabel("Don't have an account?");
    footText->setObjectName("footerText");
    footLay->addStretch();
    footLay->addWidget(footText);
    m_registerBtn = new QPushButton("Sign Up");
    m_registerBtn->setObjectName("linkBtn");
    m_registerBtn->setCursor(Qt::PointingHandCursor);
    footLay->addWidget(m_registerBtn);
    footLay->addStretch();
    cardLay->addWidget(m_footerRow);

    root->addWidget(card, 0, Qt::AlignHCenter);
    root->addStretch();

    // ---- Connections ----
    connect(m_loginBtn, &QPushButton::clicked, this, &LoginWidget::submit);
    connect(m_registerBtn, &QPushButton::clicked, this, &LoginWidget::registerRequested);
    connect(m_passwordEdit, &QLineEdit::returnPressed, this, &LoginWidget::submit);
    connect(m_codeEdit, &QLineEdit::returnPressed, this, &LoginWidget::submit);
    connect(m_usernameEdit, &QLineEdit::returnPressed, this, [this]() {
        m_passwordEdit->setFocus();
    });
    connect(m_usernameEdit, &QLineEdit::textChanged, this, [this](const QString&) {
        updateTrustedHint();
    });
}

void LoginWidget::updateTrustedHint()
{
    const QString username = m_usernameEdit->text().trimmed();
    const bool remembered = !username.isEmpty()
        && !Settings::instance().trustedToken(username).isEmpty();
    m_trustedHint->setVisible(remembered && !m_2faMode);
}

void LoginWidget::submit()
{
    if (m_2faMode) {
        QString code = m_codeEdit->text().trimmed();
        if (code.isEmpty()) {
            showError(m_emailMode ? "Enter the 6-digit code from the email"
                                  : "Enter the 6-digit code from your authenticator app");
            return;
        }
        if (m_emailMode) {
            static const QRegularExpression sixDigits("^\\d{6}$");
            if (!sixDigits.match(code).hasMatch()) {
                showError("The email code is exactly 6 digits — check the email and try again.");
                m_codeEdit->clear();
                m_codeEdit->setFocus();
                return;
            }
            emit twoFactorRequested(code);
            return;
        }
        if (looksLikeSetupKey(code)) {
            showError("That's the setup key (it never changes). Enter the current 6-digit code "
                      "generated by your authenticator app — or a backup code.");
            m_codeEdit->clear();
            m_codeEdit->setFocus();
            return;
        }
        emit twoFactorRequested(code);
        return;
    }
    emit loginRequested(m_usernameEdit->text().trimmed(), m_passwordEdit->text());
}

void LoginWidget::setLoading(bool loading)
{
    m_loginBtn->setEnabled(!loading);
    m_loginBtn->setText(loading ? (m_2faMode ? "Verifying..." : "Signing in...")
                                : (m_2faMode ? "Verify" : "Sign In"));
    m_loadingLabel->setVisible(loading);
    if (loading) m_errorLabel->hide();
}

void LoginWidget::showError(const QString& error, bool clearCode)
{
    m_errorLabel->setText(error);
    m_errorLabel->show();
    setLoading(false);
    if (m_2faMode && clearCode) {
        // Start each retry with a fresh entry: codes are single-use
        m_codeEdit->clear();
        m_codeEdit->setFocus();
    }
}

void LoginWidget::show2faStep()
{
    m_emailMode = false;
    m_tfaTitle->setText("🔐 Two-factor authentication");
    m_tfaDevCode->hide();
    m_tfaResend->hide();
    m_codeEdit->setPlaceholderText("6-digit code or backup code");
    showTwoFactorCommon("Two-factor authentication",
                        "Enter the code from your authenticator app, or a backup code.");
}

void LoginWidget::showEmailStep(const QString& hint, const QString& devCode)
{
    m_emailMode = true;
    m_tfaTitle->setText("📧 Email verification");
    m_tfaResend->show();
    m_codeEdit->setPlaceholderText("6-digit code from email");
    if (devCode.isEmpty()) {
        m_tfaDevCode->hide();
    } else {
        m_tfaDevCode->setText("Dev code: " + devCode);
        m_tfaDevCode->show();
    }
    showTwoFactorCommon("Email verification", hint);
}

void LoginWidget::updateEmailStep(const QString& hint, const QString& devCode)
{
    showEmailStep(hint, devCode);
}

void LoginWidget::showTwoFactorCommon(const QString& subtitle, const QString& hint)
{
    m_2faMode = true;
    m_subtitle->setText(subtitle);
    m_tfaHint->setText(hint);
    m_tfaPanel->show();
    m_codeEdit->clear();
    m_codeEdit->setFocus();
    m_usernameEdit->setEnabled(false);
    m_passwordEdit->setEnabled(false);
    m_rememberCheck->hide();
    m_trustedHint->hide();
    m_footerRow->hide();
    m_errorLabel->hide();
    m_loadingLabel->hide();
    m_loginBtn->setEnabled(true);
    m_loginBtn->setText("Verify");
}

void LoginWidget::resetToLogin()
{
    m_2faMode = false;
    m_emailMode = false;
    m_tfaDevCode->hide();
    m_tfaResend->hide();
    m_subtitle->setText("Sign in to continue");
    m_tfaPanel->hide();
    m_codeEdit->clear();
    m_usernameEdit->setEnabled(true);
    m_passwordEdit->setEnabled(true);
    m_rememberCheck->show();
    updateTrustedHint();
    m_footerRow->show();
    m_errorLabel->hide();
    m_loadingLabel->hide();
    m_loginBtn->setEnabled(true);
    m_loginBtn->setText("Sign In");
    m_passwordEdit->clear();
}
