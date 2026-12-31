#include "SudoDialog.h"
#include "../network/ApiClient.h"

#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>

SudoDialog::SudoDialog(ApiClient* api, const QString& reason, QWidget* parent)
    : QDialog(parent), m_api(api), m_reason(reason)
{
    setObjectName("sudoDialog");
    setWindowTitle("Confirm it's you");
    setMinimumWidth(400);

    QVBoxLayout* root = new QVBoxLayout(this);
    root->setContentsMargins(22, 20, 22, 18);
    root->setSpacing(10);

    QLabel* title = new QLabel("🔐  Confirm it's you");
    title->setObjectName("dialogTitle");
    root->addWidget(title);

    m_desc = new QLabel(m_reason.isEmpty()
        ? QString("This is a sensitive action, so please confirm it's really you.")
        : m_reason);
    m_desc->setObjectName("sectionDesc");
    m_desc->setWordWrap(true);
    root->addWidget(m_desc);

    m_code = new QLineEdit();
    m_code->setObjectName("codeInput");
    m_code->setPlaceholderText("…");
    m_code->setAlignment(Qt::AlignCenter);
    m_code->setEnabled(false);
    connect(m_code, &QLineEdit::returnPressed, this, &SudoDialog::submit);
    root->addWidget(m_code);

    m_error = new QLabel();
    m_error->setObjectName("error");
    m_error->setWordWrap(true);
    m_error->hide();
    root->addWidget(m_error);

    QHBoxLayout* row = new QHBoxLayout();
    m_resendBtn = new QPushButton("Resend code");
    m_resendBtn->setObjectName("linkBtn");
    m_resendBtn->setCursor(Qt::PointingHandCursor);
    m_resendBtn->hide();
    connect(m_resendBtn, &QPushButton::clicked, this, [this]() {
        m_resendBtn->setEnabled(false);
        m_error->hide();
        m_api->startSudo([this](const QJsonObject& resp, const QString& error) {
            m_resendBtn->setEnabled(true);
            if (!error.isEmpty()) { showError(error); return; }
            applyMethod(resp["method"].toString(), resp["masked_email"].toString());
            m_code->clear();
            m_code->setFocus();
        });
    });
    row->addWidget(m_resendBtn);

    row->addStretch();

    m_cancelBtn = new QPushButton("Cancel");
    m_cancelBtn->setObjectName("ghostBtn");
    m_cancelBtn->setCursor(Qt::PointingHandCursor);
    connect(m_cancelBtn, &QPushButton::clicked, this, &QDialog::reject);
    row->addWidget(m_cancelBtn);

    m_okBtn = new QPushButton("Confirm");
    m_okBtn->setObjectName("primaryBtn");
    m_okBtn->setCursor(Qt::PointingHandCursor);
    m_okBtn->setEnabled(false);
    connect(m_okBtn, &QPushButton::clicked, this, &SudoDialog::submit);
    row->addWidget(m_okBtn);
    root->addLayout(row);

    // Figure out which verification method this account uses.
    m_api->startSudo([this](const QJsonObject& resp, const QString& error) {
        if (!isVisible()) return;  // user already cancelled
        if (!error.isEmpty()) { showError(error); return; }
        applyMethod(resp["method"].toString(), resp["masked_email"].toString());
        if (!resp["sudo_until"].toString().isEmpty())
            m_sudoUntilIso = resp["sudo_until"].toString();
    });
}

void SudoDialog::applyMethod(const QString& method, const QString& maskedEmail)
{
    m_method = method;

    if (method == "open") {
        // The 20-minute window is already open (e.g. right after login).
        accept();
        return;
    }

    m_code->setEnabled(true);
    m_okBtn->setEnabled(true);

    if (method == "totp") {
        m_desc->setText((m_reason.isEmpty() ? QString("Sensitive action") : m_reason)
            + "\n\nEnter the 6-digit code from your authenticator app.");
        m_code->setPlaceholderText("000000");
        m_code->setEchoMode(QLineEdit::Normal);
        m_code->setMaxLength(16);
    } else if (method == "email") {
        m_desc->setText((m_reason.isEmpty() ? QString("Sensitive action") : m_reason)
            + QString("\n\nWe emailed a 6-digit code to %1. Enter it below.").arg(maskedEmail));
        m_code->setPlaceholderText("000000");
        m_code->setEchoMode(QLineEdit::Normal);
        m_code->setMaxLength(16);
        m_resendBtn->setVisible(true);
    } else {
        // No 2FA on the account: the password is the confirmation.
        m_desc->setText((m_reason.isEmpty() ? QString("Sensitive action") : m_reason)
            + "\n\nEnter your account password to confirm.");
        m_code->setPlaceholderText("Password");
        m_code->setEchoMode(QLineEdit::Password);
        m_code->setMaxLength(200);
    }
    m_code->setFocus();
}

void SudoDialog::submit()
{
    if (m_pending || m_code->text().trimmed().isEmpty()) {
        if (!m_pending && m_code->text().trimmed().isEmpty())
            showError("Fill in the field above first.");
        return;
    }
    m_pending = true;
    m_okBtn->setEnabled(false);
    m_error->hide();

    const QString code = m_code->text().trimmed();
    m_api->verifySudo(code, [this](const QJsonObject& resp, const QString& error) {
        m_pending = false;
        if (!error.isEmpty()) {
            m_okBtn->setEnabled(true);
            showError(error);
            m_code->clear();
            m_code->setFocus();
            return;
        }
        m_sudoUntilIso = resp["sudo_until"].toString();
        accept();
    });
}

void SudoDialog::showError(const QString& message)
{
    if (message.isEmpty()) return;
    m_error->setText(message);
    m_error->show();
}

bool SudoDialog::confirm(ApiClient* api, QWidget* parent, const QString& reason,
                         QString* sudoUntilIso)
{
    SudoDialog dlg(api, reason, parent);
    if (dlg.exec() != QDialog::Accepted) return false;
    if (sudoUntilIso) *sudoUntilIso = dlg.m_sudoUntilIso;
    return true;
}
