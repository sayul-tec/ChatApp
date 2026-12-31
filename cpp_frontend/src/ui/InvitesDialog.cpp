#include "InvitesDialog.h"
#include "../network/ApiClient.h"

#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QLabel>
#include <QPushButton>
#include <QComboBox>
#include <QScrollArea>
#include <QFrame>
#include <QMessageBox>
#include <QApplication>
#include <QClipboard>
#include <QDateTime>
#include <QJsonValue>

namespace {

QString humanizeExpiry(const QString& iso)
{
    QDateTime dt = QDateTime::fromString(iso, Qt::ISODate);
    if (!dt.isValid()) return QString();
    dt = dt.toUTC();
    const qint64 secs = QDateTime::currentDateTimeUtc().secsTo(dt);
    if (secs <= 0) return "expired";
    if (secs < 3600) return QString("expires in %1 min").arg(qMax<qint64>(1, secs / 60));
    if (secs < 86400) return QString("expires in %1 h").arg(secs / 3600);
    return QString("expires in %1 day(s)").arg(secs / 86400);
}

} // namespace

InvitesDialog::InvitesDialog(ApiClient* api, const QString& serverId, const QString& serverName,
                             const QString& ownerId, const QString& myUserId, QWidget* parent)
    : QDialog(parent), m_api(api), m_serverId(serverId), m_serverName(serverName),
      m_ownerId(ownerId), m_myUserId(myUserId)
{
    setWindowTitle("Invite people");
    setMinimumSize(560, 480);
    setStyleSheet(R"(
        QDialog { background: #313338; }
        QScrollArea { background: transparent; border: none; }
        QWidget#rowsHost { background: transparent; }
        QFrame#inviteRow { background: #2b2d31; border: 1px solid #3a3c42; border-radius: 6px; }
        QLabel { color: #b5bac1; }
        QLabel#dialogTitle { color: #f2f3f5; font-size: 18px; font-weight: 600; }
        QLabel#inviteCode { color: #00d4ff; font-family: Consolas, monospace; font-size: 16px;
                            font-weight: 600; }
        QLabel#rowMeta { color: #949ba4; font-size: 12px; }
        QLabel#statusLine { color: #23a55a; font-size: 12px; }
        QComboBox { background: #1e1f22; border: 1px solid #3a3c42; border-radius: 6px;
                    color: #dbdee1; padding: 5px 8px; }
        QComboBox QAbstractItemView { background: #2b2d31; color: #dbdee1;
                                      selection-background-color: #5865f2; }
        QPushButton { background: #4e5058; color: white; border: none; border-radius: 6px;
                      padding: 6px 12px; }
        QPushButton:hover { background: #5d6069; }
        QPushButton#primary { background: #5865f2; }
        QPushButton#primary:hover { background: #4752c4; }
        QPushButton#danger { background: #da373c; }
        QPushButton#danger:hover { background: #a12828; }
    )");

    QVBoxLayout* root = new QVBoxLayout(this);
    root->setContentsMargins(18, 16, 18, 14);
    root->setSpacing(10);

    QLabel* title = new QLabel("Invite people to " + m_serverName);
    title->setObjectName("dialogTitle");
    root->addWidget(title);

    QLabel* subtitle = new QLabel("Share a code with a friend — they click + on the server bar "
                                  "and choose \"Join with code\".");
    subtitle->setWordWrap(true);
    root->addWidget(subtitle);

    // --- create row ---
    QHBoxLayout* createRow = new QHBoxLayout();
    createRow->setSpacing(8);
    createRow->addWidget(new QLabel("Expires:"));
    m_expiryCombo = new QComboBox();
    m_expiryCombo->addItem("Never", 0);
    m_expiryCombo->addItem("30 minutes", 30);
    m_expiryCombo->addItem("1 hour", 60);
    m_expiryCombo->addItem("6 hours", 6 * 60);
    m_expiryCombo->addItem("12 hours", 12 * 60);
    m_expiryCombo->addItem("24 hours", 24 * 60);
    m_expiryCombo->addItem("7 days", 7 * 24 * 60);
    createRow->addWidget(m_expiryCombo);
    createRow->addWidget(new QLabel("Uses:"));
    m_usesCombo = new QComboBox();
    m_usesCombo->addItem("No limit", 0);
    m_usesCombo->addItem("1 use", 1);
    m_usesCombo->addItem("5 uses", 5);
    m_usesCombo->addItem("10 uses", 10);
    m_usesCombo->addItem("25 uses", 25);
    m_usesCombo->addItem("50 uses", 50);
    m_usesCombo->addItem("100 uses", 100);
    createRow->addWidget(m_usesCombo);
    createRow->addStretch();
    QPushButton* createBtn = new QPushButton("Create invite");
    createBtn->setObjectName("primary");
    connect(createBtn, &QPushButton::clicked, this, &InvitesDialog::createInvite);
    createRow->addWidget(createBtn);
    root->addLayout(createRow);

    m_status = new QLabel();
    m_status->setObjectName("statusLine");
    m_status->setWordWrap(true);
    m_status->hide();
    root->addWidget(m_status);

    // --- invite rows in a scroll area ---
    QScrollArea* scroll = new QScrollArea();
    scroll->setWidgetResizable(true);
    QWidget* host = new QWidget();
    host->setObjectName("rowsHost");
    m_rowsLayout = new QVBoxLayout(host);
    m_rowsLayout->setContentsMargins(0, 0, 0, 0);
    m_rowsLayout->setSpacing(8);
    m_rowsLayout->addStretch();
    scroll->setWidget(host);
    root->addWidget(scroll, 1);

    QHBoxLayout* footRow = new QHBoxLayout();
    footRow->addStretch();
    QPushButton* closeBtn = new QPushButton("Close");
    connect(closeBtn, &QPushButton::clicked, this, &QDialog::accept);
    footRow->addWidget(closeBtn);
    root->addLayout(footRow);

    reload();
    loadRole();
}

void InvitesDialog::loadRole()
{
    m_api->getServerMembers(m_serverId, [this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) return;
        const QJsonArray members = resp["members"].toArray();
        for (const QJsonValue& v : members) {
            const QJsonObject m = v.toObject();
            if (m["id"].toString() == m_myUserId) {
                m_myRole = m["role"].toString();
                break;
            }
        }
        reload();  // admins/owner may gain Revoke buttons once the role is known
    });
}

void InvitesDialog::reload()
{
    m_api->getInvites(m_serverId, [this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) {
            setStatus("Could not load invites: " + error);
            return;
        }
        buildRows(resp["invites"].toArray());
    });
}

void InvitesDialog::buildRows(const QJsonArray& invites)
{
    // Clear everything except the trailing stretch.
    while (m_rowsLayout->count() > 1) {
        QLayoutItem* item = m_rowsLayout->takeAt(0);
        if (item->widget()) item->widget()->deleteLater();
        delete item;
    }

    if (invites.isEmpty()) {
        QLabel* empty = new QLabel("No invites yet — create one above.");
        empty->setAlignment(Qt::AlignCenter);
        m_rowsLayout->insertWidget(0, empty);
        return;
    }

    int index = 0;
    for (const QJsonValue& v : invites) {
        const QJsonObject invite = v.toObject();
        const QString code = invite["code"].toString();

        QFrame* row = new QFrame();
        row->setObjectName("inviteRow");

        QHBoxLayout* rowLay = new QHBoxLayout(row);
        rowLay->setContentsMargins(12, 10, 12, 10);
        rowLay->setSpacing(10);

        QVBoxLayout* textCol = new QVBoxLayout();
        textCol->setSpacing(2);

        QLabel* codeLabel = new QLabel(code);
        codeLabel->setObjectName("inviteCode");
        codeLabel->setTextInteractionFlags(Qt::TextSelectableByMouse);
        textCol->addWidget(codeLabel);

        QLabel* meta = new QLabel(describe(invite));
        meta->setObjectName("rowMeta");
        meta->setWordWrap(true);
        textCol->addWidget(meta);

        rowLay->addLayout(textCol, 1);

        QPushButton* copyBtn = new QPushButton("Copy");
        copyBtn->setCursor(Qt::PointingHandCursor);
        connect(copyBtn, &QPushButton::clicked, this, [this, code]() { copyCode(code); });
        rowLay->addWidget(copyBtn);

        if (canRevoke(invite)) {
            QPushButton* revokeBtn = new QPushButton("Revoke");
            revokeBtn->setObjectName("danger");
            revokeBtn->setCursor(Qt::PointingHandCursor);
            connect(revokeBtn, &QPushButton::clicked, this, [this, code]() { revokeInvite(code); });
            rowLay->addWidget(revokeBtn);
        }

        m_rowsLayout->insertWidget(index++, row);
    }
}

bool InvitesDialog::canRevoke(const QJsonObject& invite) const
{
    if (invite["permanent"].toBool()) return false;
    if (invite["created_by"].toString() == m_myUserId) return true;
    if (m_ownerId == m_myUserId) return true;
    return m_myRole == "admin";
}

QString InvitesDialog::describe(const QJsonObject& invite) const
{
    QStringList parts;

    const QString creator = invite["created_by_username"].toString();
    if (invite["permanent"].toBool()) {
        parts << "Permanent — always works, can't be revoked";
    } else {
        const QString expiry = humanizeExpiry(invite["expires_at"].toString());
        parts << (expiry.isEmpty() ? "Never expires" : expiry);

        const int maxUses = invite["max_uses"].toInt();
        const int uses = invite["uses"].toInt();
        if (maxUses > 0) {
            parts << QString("%1 of %2 uses").arg(uses).arg(maxUses);
        } else {
            parts << QString("%1 uses — no limit").arg(uses);
        }
    }
    if (!creator.isEmpty()) parts << "by " + creator;

    if (invite["used_up"].toBool()) parts.prepend("Used up");
    return parts.join(" · ");
}

void InvitesDialog::createInvite()
{
    const int maxAge = m_expiryCombo->currentData().toInt();   // minutes, 0 = never
    const int maxUses = m_usesCombo->currentData().toInt();    // 0 = unlimited

    m_api->createInvite(m_serverId, maxUses, maxAge,
                        [this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) {
            setStatus("Could not create the invite: " + error);
            return;
        }
        const QString code = resp["code"].toString();
        if (code.isEmpty()) {
            setStatus("The server did not return an invite code.");
            return;
        }
        QApplication::clipboard()->setText(code);
        setStatus(QString("Created %1 and copied it to your clipboard.").arg(code));
        reload();
    });
}

void InvitesDialog::copyCode(const QString& code)
{
    QApplication::clipboard()->setText(code);
    setStatus("Copied " + code + " — send it to your friend.");
}

void InvitesDialog::revokeInvite(const QString& code)
{
    const auto answer = QMessageBox::question(this, "Revoke invite",
        QString("Revoke %1?\n\nAnyone who hasn't joined yet won't be able to use it.").arg(code),
        QMessageBox::Yes | QMessageBox::No, QMessageBox::No);
    if (answer != QMessageBox::Yes) return;

    m_api->deleteInvite(m_serverId, code, [this, code](const QJsonObject&, const QString& error) {
        if (!error.isEmpty()) {
            setStatus("Could not revoke the invite: " + error);
            return;
        }
        setStatus("Revoked " + code + ".");
        reload();
    });
}

void InvitesDialog::setStatus(const QString& text)
{
    m_status->setText(text);
    m_status->setVisible(!text.isEmpty());
}
