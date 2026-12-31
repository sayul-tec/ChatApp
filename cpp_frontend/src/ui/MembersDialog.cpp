#include "MembersDialog.h"
#include "../network/ApiClient.h"
#include "../utils/AvatarCache.h"

#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QLabel>
#include <QListWidget>
#include <QPushButton>
#include <QMenu>
#include <QMessageBox>
#include <QJsonArray>
#include <QAction>

namespace {

QWidget* memberRow(const QString& username, const QString& avatarUrl, const QString& role,
                   const QString& status)
{
    QWidget* row = new QWidget();
    QHBoxLayout* lay = new QHBoxLayout(row);
    lay->setContentsMargins(4, 2, 4, 2);
    lay->setSpacing(8);

    // Presence dot
    QString dot = "⚫";
    if (status == "online") dot = "🟢";
    else if (status == "idle") dot = "🟡";
    else if (status == "dnd") dot = "🔴";
    QLabel* dotLabel = new QLabel(dot);
    dotLabel->setStyleSheet("font-size: 10px;");
    dotLabel->setFixedWidth(14);
    lay->addWidget(dotLabel);

    QLabel* avatar = new QLabel();
    avatar->setFixedSize(28, 28);
    if (!avatarUrl.isEmpty()) {
        AvatarCache::instance().applyCircle(avatar, avatarUrl, 28);
    }
    lay->addWidget(avatar);

    QString nameText = username;
    if (role == "owner") nameText += "   👑";
    else if (role == "admin") nameText += "   🛡";
    QLabel* name = new QLabel(nameText);
    lay->addWidget(name);
    lay->addStretch();
    return row;
}

} // namespace

MembersDialog::MembersDialog(ApiClient* api, const QString& serverId, const QString& serverName,
                             const QString& ownerId, const QString& currentUserId, QWidget* parent)
    : QDialog(parent), m_api(api), m_serverId(serverId), m_ownerId(ownerId),
      m_currentUserId(currentUserId), m_isOwner(ownerId == currentUserId)
{
    setObjectName("membersDialog");
    setWindowTitle("Members");
    setMinimumSize(400, 460);

    QVBoxLayout* root = new QVBoxLayout(this);
    root->setContentsMargins(18, 16, 18, 14);
    root->setSpacing(8);

    QLabel* title = new QLabel("Members — " + serverName);
    title->setObjectName("dialogTitle");
    root->addWidget(title);

    if (m_isOwner) {
        QLabel* hint = new QLabel("Right-click a member to kick, ban or promote them.");
        hint->setObjectName("sectionDesc");
        root->addWidget(hint);
    }
    m_members = new QListWidget();
    m_members->setObjectName("membersList");
    m_members->setContextMenuPolicy(Qt::CustomContextMenu);
    connect(m_members, &QListWidget::customContextMenuRequested, this, &MembersDialog::onMemberMenu);
    root->addWidget(m_members, 1);

    m_bansHeader = new QLabel("Banned users");
    m_bansHeader->setObjectName("sectionTitle");
    root->addWidget(m_bansHeader);

    m_bans = new QListWidget();
    m_bans->setObjectName("bansList");
    m_bans->setMaximumHeight(110);
    m_bans->setContextMenuPolicy(Qt::CustomContextMenu);
    connect(m_bans, &QListWidget::customContextMenuRequested, this, &MembersDialog::onBanMenu);
    root->addWidget(m_bans);

    // The bans section appears once we know we can moderate (owner or mod).
    m_bansHeader->hide();
    m_bans->hide();

    m_error = new QLabel();
    m_error->setObjectName("error");
    m_error->setWordWrap(true);
    m_error->hide();
    root->addWidget(m_error);

    QHBoxLayout* foot = new QHBoxLayout();
    foot->addStretch();
    QPushButton* closeBtn = new QPushButton("Close");
    closeBtn->setObjectName("ghostBtn");
    closeBtn->setCursor(Qt::PointingHandCursor);
    connect(closeBtn, &QPushButton::clicked, this, &QDialog::accept);
    foot->addWidget(closeBtn);
    root->addLayout(foot);

    reload();
}

void MembersDialog::reload()
{
    m_error->hide();
    m_api->getServerMembers(m_serverId, [this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) { showError(error); return; }
        populateMembers(resp);
    });
}

void MembersDialog::populateMembers(const QJsonObject& resp)
{
    m_membersCache = resp["members"].toArray();

    // My role decides what the context menu offers.
    m_myRole.clear();
    for (const QJsonValue& v : m_membersCache) {
        const QJsonObject u = v.toObject();
        const QString id = u["id"].toString();
        if (id == m_currentUserId) m_myRole = u["role"].toString();
        if (!m_presence.contains(id)) m_presence[id] = u["status"].toString();
    }
    m_canModerate = m_isOwner || m_myRole == "admin";
    renderMemberRows();

    if (m_canModerate) {
        m_bansHeader->show();
        m_bans->show();
        m_api->getBans(m_serverId, [this](const QJsonObject& resp2, const QString& error) {
            if (!error.isEmpty()) return;  // member list matters most; stay quiet
            populateBans(resp2);
        });
    } else {
        m_bansHeader->hide();
        m_bans->hide();
    }
}

void MembersDialog::renderMemberRows()
{
    m_members->clear();
    for (const QJsonValue& v : m_membersCache) {
        const QJsonObject u = v.toObject();
        const QString id = u["id"].toString();
        const QString username = u["username"].toString();
        const QString role = u["role"].toString();
        const QString status = m_presence.value(id, u["status"].toString());

        QListWidgetItem* item = new QListWidgetItem(m_members);
        item->setData(Qt::UserRole, id);
        item->setData(Qt::UserRole + 1, username);
        item->setData(Qt::UserRole + 2, role);
        item->setSizeHint(QSize(0, 36));
        m_members->setItemWidget(item, memberRow(username, u["avatar_url"].toString(), role, status));
    }
}

void MembersDialog::updatePresence(const QString& userId, const QString& status)
{
    m_presence[userId] = status;
    renderMemberRows();
}

void MembersDialog::populateBans(const QJsonObject& resp)
{
    m_bans->clear();
    const QJsonArray bans = resp["bans"].toArray();
    for (const QJsonValue& v : bans) {
        const QJsonObject ban = v.toObject();
        const QJsonObject user = ban["user"].toObject();
        const QString userId = ban["user_id"].toString(
            user["id"].toString());
        const QString username = user["username"].toString("Unknown user");

        QListWidgetItem* item = new QListWidgetItem(m_bans);
        item->setData(Qt::UserRole, userId.isEmpty() ? user["id"].toString() : userId);
        item->setData(Qt::UserRole + 1, username);
        item->setSizeHint(QSize(0, 34));
        m_bans->setItemWidget(item, memberRow(username, user["avatar_url"].toString(), "", "offline"));
    }
}

void MembersDialog::onMemberMenu(const QPoint& pos)
{
    if (!m_canModerate) return;
    QListWidgetItem* item = m_members->itemAt(pos);
    if (!item) return;

    const QString userId = item->data(Qt::UserRole).toString();
    const QString username = item->data(Qt::UserRole + 1).toString();
    const QString role = item->data(Qt::UserRole + 2).toString();
    if (userId.isEmpty() || userId == m_currentUserId) return;     // no self-kick/ban
    if (userId == m_ownerId) return;                                // owner is untouchable
    if (!m_isOwner && role == "admin") return;                      // mods can't touch mods

    QMenu menu(this);
    QAction* kick = menu.addAction("👢  Kick from server");
    QAction* ban = menu.addAction("⛔  Ban from server");
    QAction* modAction = nullptr;
    if (m_isOwner) {
        menu.addSeparator();
        modAction = menu.addAction(role == "admin"
            ? "🛡  Remove moderator"
            : "🛡  Make moderator");
    }

    QAction* chosen = menu.exec(m_members->viewport()->mapToGlobal(pos));
    if (!chosen) return;

    if (chosen == kick) {
        m_api->kickMember(m_serverId, userId,
                          [this](const QJsonObject&, const QString& error) {
            if (!error.isEmpty()) { showError(error); return; }
            emit membershipChanged();
            reload();
        });
    } else if (chosen == ban) {
        banUser(userId, username);
    } else if (chosen == modAction) {
        setModerator(userId, username, role != "admin");
    }
}

void MembersDialog::setModerator(const QString& userId, const QString& username, bool promote)
{
    auto done = [this, promote](const QJsonObject&, const QString& error) {
        if (!error.isEmpty()) { showError(error); return; }
        emit membershipChanged();
        reload();
    };
    if (promote) m_api->promoteModerator(m_serverId, userId, done);
    else m_api->demoteModerator(m_serverId, userId, done);
}

void MembersDialog::banUser(const QString& userId, const QString& username)
{
    const auto answer = QMessageBox::question(
        this, "Ban member",
        QString("Ban %1 from this server?\n\nThey are removed right away and cannot "
                "join again with any invite until you unban them.").arg(username),
        QMessageBox::Yes | QMessageBox::No);
    if (answer != QMessageBox::Yes) return;

    m_api->banMember(m_serverId, userId, "",
                     [this](const QJsonObject&, const QString& error) {
        if (!error.isEmpty()) { showError(error); return; }
        emit membershipChanged();
        reload();
    });
}

void MembersDialog::onBanMenu(const QPoint& pos)
{
    if (!m_canModerate) return;
    QListWidgetItem* item = m_bans->itemAt(pos);
    if (!item) return;

    const QString userId = item->data(Qt::UserRole).toString();
    const QString username = item->data(Qt::UserRole + 1).toString();
    if (userId.isEmpty()) return;

    QMenu menu(this);
    QAction* unban = menu.addAction("✅  Unban " + username);
    if (menu.exec(m_bans->viewport()->mapToGlobal(pos)) != unban) return;

    m_api->unbanMember(m_serverId, userId,
                       [this](const QJsonObject&, const QString& error) {
        if (!error.isEmpty()) { showError(error); return; }
        emit membershipChanged();
        reload();
    });
}

void MembersDialog::showError(const QString& message)
{
    m_error->setText(message);
    m_error->show();
}
