#include "FriendsDialog.h"
#include "../network/ApiClient.h"

#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QListWidget>
#include <QLineEdit>
#include <QLabel>
#include <QPushButton>
#include <QTabWidget>
#include <QMessageBox>
#include <QJsonArray>
#include <QJsonObject>
#include <QColor>

namespace {

QLabel* makeDotLabel(const QString& dot)
{
    QLabel* l = new QLabel(dot);
    l->setFixedWidth(18);
    l->setStyleSheet("font-size: 12px;");
    return l;
}

} // namespace

FriendsDialog::FriendsDialog(ApiClient* api, QWidget* parent)
    : QDialog(parent), m_api(api)
{
    setWindowTitle("Friends");
    setMinimumSize(520, 460);
    setStyleSheet(R"(
        QDialog { background: #313338; }
        QTabWidget::pane { border: 1px solid #3a3c42; background: #2b2d31; border-radius: 6px; }
        QTabBar::tab { background: #2b2d31; color: #b5bac1; padding: 8px 14px; }
        QTabBar::tab:selected { background: #5865f2; color: white; border-radius: 4px; }
        QListWidget { background: #2b2d31; border: none; color: #dbdee1; font-size: 14px; }
        QLineEdit { background: #1e1f22; border: 1px solid #3a3c42; border-radius: 6px;
                    color: #dbdee1; padding: 6px 8px; }
        QPushButton { background: #4e5058; color: white; border: none; border-radius: 6px;
                      padding: 6px 12px; }
        QPushButton:hover { background: #5d6069; }
        QPushButton#primary { background: #5865f2; }
        QPushButton#primary:hover { background: #4752c4; }
        QPushButton#danger { background: #da373c; }
        QPushButton#danger:hover { background: #a12828; }
        QLabel { color: #b5bac1; }
    )");

    QVBoxLayout* root = new QVBoxLayout(this);

    // Add friend row
    QHBoxLayout* addRow = new QHBoxLayout();
    m_addEdit = new QLineEdit();
    m_addEdit->setPlaceholderText("Add a friend by username…");
    addRow->addWidget(m_addEdit, 1);
    QPushButton* addBtn = new QPushButton("Send request");
    addBtn->setObjectName("primary");
    connect(addBtn, &QPushButton::clicked, this, &FriendsDialog::addFriendFlow);
    connect(m_addEdit, &QLineEdit::returnPressed, this, &FriendsDialog::addFriendFlow);
    addRow->addWidget(addBtn);
    root->addLayout(addRow);

    QTabWidget* tabs = new QTabWidget();

    // --- Friends tab ---
    QWidget* friendsPage = new QWidget();
    QVBoxLayout* friendsLay = new QVBoxLayout(friendsPage);
    m_friendsList = new QListWidget();
    friendsLay->addWidget(m_friendsList);
    tabs->addTab(friendsPage, "Friends");

    // --- Requests tab ---
    QWidget* reqPage = new QWidget();
    QVBoxLayout* reqLay = new QVBoxLayout(reqPage);
    reqLay->addWidget(new QLabel("Incoming"));
    m_incomingList = new QListWidget();
    m_incomingList->setMaximumHeight(160);
    reqLay->addWidget(m_incomingList);
    reqLay->addWidget(new QLabel("Sent (waiting for a reply)"));
    m_outgoingList = new QListWidget();
    m_outgoingList->setMaximumHeight(120);
    reqLay->addWidget(m_outgoingList);
    reqLay->addStretch();
    tabs->addTab(reqPage, "Requests");

    // --- Blocked tab ---
    QWidget* blockPage = new QWidget();
    QVBoxLayout* blockLay = new QVBoxLayout(blockPage);
    m_blockedList = new QListWidget();
    blockLay->addWidget(m_blockedList);
    tabs->addTab(blockPage, "Blocked");

    root->addWidget(tabs, 1);

    refresh();
}

QString FriendsDialog::statusDot(const QString& status)
{
    if (status == "online") return "🟢";
    if (status == "idle") return "🟡";
    if (status == "dnd") return "🔴";
    if (status.isEmpty() || status == "offline" || status == "invisible") return "⚫";
    return "🟢";
}

QString FriendsDialog::dotFor(const QString& userId) const
{
    return statusDot(m_presence.value(userId, "offline"));
}

void FriendsDialog::refresh()
{
    loadFriends();
    loadRequests();
    loadBlocked();
}

void FriendsDialog::loadFriends()
{
    if (!m_api) return;
    m_api->getFriends([this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) return;
        m_friendsList->clear();
        const QJsonArray arr = resp["friends"].toArray();
        for (const QJsonValue& v : arr) {
            const QJsonObject u = v.toObject();
            const QString id = u["id"].toString();
            const QString name = u["username"].toString();
            m_friendNames[id] = name;
            if (!m_presence.contains(id)) m_presence[id] = u["status"].toString();

            QListWidgetItem* item = new QListWidgetItem(m_friendsList);
            item->setSizeHint(QSize(0, 42));
            QWidget* row = new QWidget();
            QHBoxLayout* lay = new QHBoxLayout(row);
            lay->setContentsMargins(6, 2, 6, 2);
            lay->addWidget(makeDotLabel(dotFor(id)));
            QLabel* nameLabel = new QLabel(name);
            nameLabel->setObjectName("friendName");
            nameLabel->setStyleSheet("color: #f2f3f5; font-size: 14px; font-weight: 600;");
            lay->addWidget(nameLabel, 1);

            QPushButton* msgBtn = new QPushButton("Message");
            msgBtn->setObjectName("primary");
            connect(msgBtn, &QPushButton::clicked, this, [this, id]() {
                emit openDmRequested(id);
                close();
            });
            lay->addWidget(msgBtn);

            QPushButton* removeBtn = new QPushButton("Remove");
            connect(removeBtn, &QPushButton::clicked, this, [this, id]() {
                if (QMessageBox::question(this, "Remove friend",
                        "Remove this friend from your list?") != QMessageBox::Yes) return;
                m_api->removeFriend(id, [this](const QJsonObject&, const QString&) { loadFriends(); });
            });
            lay->addWidget(removeBtn);

            QPushButton* blockBtn = new QPushButton("Block");
            blockBtn->setObjectName("danger");
            connect(blockBtn, &QPushButton::clicked, this, [this, id]() {
                m_api->blockUser(id, [this](const QJsonObject&, const QString&) {
                    loadFriends();
                    loadBlocked();
                });
            });
            lay->addWidget(blockBtn);

            m_friendsList->setItemWidget(item, row);
        }
        if (arr.isEmpty()) {
            QListWidgetItem* item = new QListWidgetItem("No friends yet — add someone above!");
            item->setForeground(QColor("#737b8a"));
            m_friendsList->addItem(item);
        }
    });
}

void FriendsDialog::loadRequests()
{
    if (!m_api) return;
    m_api->getFriendRequests([this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) return;
        m_incomingList->clear();
        m_outgoingList->clear();

        const QJsonArray incoming = resp["incoming"].toArray();
        for (const QJsonValue& v : incoming) {
            const QJsonObject r = v.toObject();
            const QString id = r["user_id"].toString();
            const QString name = r["user"].toObject()["username"].toString();
            if (!m_presence.contains(id)) m_presence[id] = r["user"].toObject()["status"].toString();

            QListWidgetItem* item = new QListWidgetItem(m_incomingList);
            item->setSizeHint(QSize(0, 40));
            QWidget* row = new QWidget();
            QHBoxLayout* lay = new QHBoxLayout(row);
            lay->setContentsMargins(6, 2, 6, 2);
            lay->addWidget(makeDotLabel(dotFor(id)));
            lay->addWidget(new QLabel(name), 1);

            QPushButton* acceptBtn = new QPushButton("Accept");
            acceptBtn->setObjectName("primary");
            connect(acceptBtn, &QPushButton::clicked, this, [this, id]() {
                m_api->acceptFriendRequest(id, [this](const QJsonObject&, const QString&) {
                    loadFriends();
                    loadRequests();
                });
            });
            lay->addWidget(acceptBtn);

            QPushButton* declineBtn = new QPushButton("Decline");
            connect(declineBtn, &QPushButton::clicked, this, [this, id]() {
                m_api->rejectFriendRequest(id, [this](const QJsonObject&, const QString&) {
                    loadRequests();
                });
            });
            lay->addWidget(declineBtn);

            m_incomingList->setItemWidget(item, row);
        }
        if (incoming.isEmpty()) {
            QListWidgetItem* item = new QListWidgetItem("Nothing waiting");
            item->setForeground(QColor("#737b8a"));
            m_incomingList->addItem(item);
        }

        const QJsonArray outgoing = resp["outgoing"].toArray();
        for (const QJsonValue& v : outgoing) {
            const QJsonObject r = v.toObject();
            m_outgoingList->addItem("⏳ " + r["user"].toObject()["username"].toString());
        }
        if (outgoing.isEmpty()) m_outgoingList->addItem("No pending sent requests");
    });
}

void FriendsDialog::loadBlocked()
{
    if (!m_api) return;
    m_api->getBlockedUsers([this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) return;
        m_blockedList->clear();
        const QJsonArray arr = resp["users"].toArray();
        for (const QJsonValue& v : arr) {
            const QJsonObject u = v.toObject();
            const QString id = u["id"].toString();
            const QString name = u["username"].toString();

            QListWidgetItem* item = new QListWidgetItem(m_blockedList);
            item->setSizeHint(QSize(0, 40));
            QWidget* row = new QWidget();
            QHBoxLayout* lay = new QHBoxLayout(row);
            lay->setContentsMargins(6, 2, 6, 2);
            lay->addWidget(new QLabel(name), 1);

            QPushButton* unblockBtn = new QPushButton("Unblock");
            connect(unblockBtn, &QPushButton::clicked, this, [this, id]() {
                m_api->unblockUser(id, [this](const QJsonObject&, const QString&) {
                    loadBlocked();
                });
            });
            lay->addWidget(unblockBtn);

            m_blockedList->setItemWidget(item, row);
        }
        if (arr.isEmpty()) {
            QListWidgetItem* item = new QListWidgetItem("You haven't blocked anyone");
            item->setForeground(QColor("#737b8a"));
            m_blockedList->addItem(item);
        }
    });
}

void FriendsDialog::addFriendFlow()
{
    const QString name = m_addEdit->text().trimmed();
    if (name.isEmpty() || !m_api) return;

    m_api->searchUsers(name, [this, name](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) {
            QMessageBox::warning(this, "Add friend", error);
            return;
        }
        const QJsonArray users = resp["users"].toArray();
        QString targetId;
        for (const QJsonValue& v : users) {
            const QJsonObject u = v.toObject();
            if (u["username"].toString().compare(name, Qt::CaseInsensitive) == 0) {
                targetId = u["id"].toString();
                break;
            }
        }
        if (targetId.isEmpty() && !users.isEmpty()) {
            targetId = users.first().toObject()["id"].toString();
        }
        if (targetId.isEmpty()) {
            QMessageBox::information(this, "Add friend", "No user with that name was found.");
            return;
        }
        m_api->sendFriendRequest(targetId, [this, name](const QJsonObject&, const QString& error) {
            if (!error.isEmpty()) {
                QMessageBox::warning(this, "Add friend", error);
                return;
            }
            m_addEdit->clear();
            QMessageBox::information(this, "Add friend",
                QString("Friend request sent to %1.").arg(name));
            loadRequests();
        });
    });
}

void FriendsDialog::updatePresence(const QString& userId, const QString& status)
{
    m_presence[userId] = status;
    // Rebuild the visible rows (cheap for a dialog this size).
    loadFriends();
}
