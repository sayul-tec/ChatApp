#include "RegisterWidget.h"
#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QLineEdit>
#include <QPushButton>
#include <QLabel>
#include <QFrame>

RegisterWidget::RegisterWidget(QWidget *parent)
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

    QLabel* subtitle = new QLabel("Create your account");
    subtitle->setObjectName("subtitle");
    subtitle->setAlignment(Qt::AlignCenter);
    cardLay->addWidget(subtitle);

    cardLay->addSpacing(16);

    m_usernameEdit = new QLineEdit();
    m_usernameEdit->setPlaceholderText("Username");
    m_usernameEdit->setObjectName("authInput");
    cardLay->addWidget(m_usernameEdit);

    m_emailEdit = new QLineEdit();
    m_emailEdit->setPlaceholderText("Email");
    m_emailEdit->setObjectName("authInput");
    cardLay->addWidget(m_emailEdit);

    m_passwordEdit = new QLineEdit();
    m_passwordEdit->setPlaceholderText("Password (min. 8 characters)");
    m_passwordEdit->setEchoMode(QLineEdit::Password);
    m_passwordEdit->setObjectName("authInput");
    cardLay->addWidget(m_passwordEdit);

    m_confirmEdit = new QLineEdit();
    m_confirmEdit->setPlaceholderText("Confirm password");
    m_confirmEdit->setEchoMode(QLineEdit::Password);
    m_confirmEdit->setObjectName("authInput");
    cardLay->addWidget(m_confirmEdit);

    m_errorLabel = new QLabel();
    m_errorLabel->setObjectName("error");
    m_errorLabel->setAlignment(Qt::AlignCenter);
    m_errorLabel->setWordWrap(true);
    m_errorLabel->hide();
    cardLay->addWidget(m_errorLabel);

    m_registerBtn = new QPushButton("Create Account");
    m_registerBtn->setObjectName("primaryBtn");
    m_registerBtn->setCursor(Qt::PointingHandCursor);
    cardLay->addWidget(m_registerBtn);

    QHBoxLayout* footLay = new QHBoxLayout();
    footLay->setContentsMargins(0, 8, 0, 0);
    QLabel* footText = new QLabel("Already have an account?");
    footText->setObjectName("footerText");
    footLay->addStretch();
    footLay->addWidget(footText);
    QPushButton* backBtn = new QPushButton("Sign In");
    backBtn->setObjectName("linkBtn");
    backBtn->setCursor(Qt::PointingHandCursor);
    connect(backBtn, &QPushButton::clicked, this, &RegisterWidget::backToLogin);
    footLay->addWidget(backBtn);
    footLay->addStretch();
    cardLay->addLayout(footLay);

    root->addWidget(card, 0, Qt::AlignHCenter);
    root->addStretch();

    // ---- Logic ----
    connect(m_registerBtn, &QPushButton::clicked, this, [this]() {
        if (m_passwordEdit->text() != m_confirmEdit->text()) {
            showError("Passwords do not match");
            return;
        }
        if (m_passwordEdit->text().length() < 8) {
            showError("Password must be at least 8 characters");
            return;
        }
        emit registerRequested(m_usernameEdit->text().trimmed(),
                               m_emailEdit->text().trimmed(),
                               m_passwordEdit->text());
    });
    connect(m_confirmEdit, &QLineEdit::returnPressed, m_registerBtn, &QPushButton::click);
}

void RegisterWidget::setLoading(bool loading)
{
    m_registerBtn->setEnabled(!loading);
    m_registerBtn->setText(loading ? "Creating..." : "Create Account");
}

void RegisterWidget::showError(const QString& error)
{
    m_errorLabel->setText(error);
    m_errorLabel->show();
    setLoading(false);
}
