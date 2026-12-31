#include "MembersPanelWidget.h"
#include "../utils/AvatarCache.h"

#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QScrollArea>
#include <QButtonGroup>
#include <QMenu>
#include <QAction>
#include <QJsonObject>
#include <QPainter>
#include <QPixmap>
#include <QApplication>
#include <QClipboard>
#include <algorithm>

namespace {

QColor nameColor(const QString& name)
{
    static const QList<QColor> palette = {
        QColor("#7dd3fc"), QColor("#86efac"), QColor("#fca5a5"),
        QColor("#d8b4fe"), QColor("#fde68a"), QColor("#67e8f9"),
        QColor("#a7f3d0"), QColor("#f9a8d4"),
    };
    return palette[qHash(name) % palette.size()];
}

QPixmap initialsPixmap(const QString& name, int size)
{
    QPixmap pm(size, size);
    pm.fill(Qt::transparent);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing);
    p.setBrush(QColor("#35373c"));
    p.setPen(Qt::NoPen);
    p.drawEllipse(0, 0, size, size);
    p.setPen(nameColor(name));
    QFont f = p.font();
    f.setBold(true);
    f.setPixelSize(size / 2);
    p.setFont(f);
    p.drawText(QRect(0, 0, size, size), Qt::AlignCenter,
               name.isEmpty() ? "?" : name.left(1).toUpper());
    p.end();
    return pm;
}

QString statusText(const QString& status)
{
    if (status == "online") return "Online";
    if (status == "idle") return "Idle";
    if (status == "dnd") return "Do Not Disturb";
    return "Offline";
}

QString statusColor(const QString& status)
{
    if (status == "online") return "#23a55a";
    if (status == "idle") return "#f0b232";
    if (status == "dnd") return "#f23f43";
    return "#80848e";
}

} // namespace

MembersPanelWidget::MembersPanelWidget(QWidget *parent)
    : QWidget(parent)
{
    setupUI();
    refreshView();
}

void MembersPanelWidget::setupUI()
{
    setObjectName("MembersPanel");
    setAttribute(Qt::WA_StyledBackground, true);
    setFixedWidth(250);

    QVBoxLayout* root = new QVBoxLayout(this);
    root->setContentsMargins(10, 12, 10, 8);
    root->setSpacing(8);

    // ---- Friends / Online tabs ----
    QHBoxLayout* tabRow = new QHBoxLayout();
    tabRow->setSpacing(6);
    m_tabFriends = new QPushButton("Friends");
    m_tabOnline = new QPushButton("Online");
    for (QPushButton* btn : { m_tabFriends, m_tabOnline }) {
        btn->setObjectName("panelTab");
        btn->setCursor(Qt::PointingHandCursor);
        btn->setCheckable(true);
        btn->setMinimumHeight(30);
        tabRow->addWidget(btn, 1);
    }
    m_tabFriends->setChecked(true);
    QButtonGroup* group = new QButtonGroup(this);
    group->addButton(m_tabFriends);
    group->addButton(m_tabOnline);
    group->setExclusive(true);
    connect(m_tabFriends, &QPushButton::clicked, this, [this]() { refreshView(); });
    connect(m_tabOnline, &QPushButton::clicked, this, [this]() { refreshView(); });
    root->addLayout(tabRow);

    // ---- Search ----
    m_search = new QLineEdit();
    m_search->setObjectName("panelSearch");
    m_search->setPlaceholderText("Search friends...");
    m_search->setClearButtonEnabled(true);
    connect(m_search, &QLineEdit::textChanged, this, [this]() { refreshView(); });
    root->addWidget(m_search);

    // ---- Scrollable list ----
    QScrollArea* scroll = new QScrollArea();
    scroll->setObjectName("panelScroll");
    scroll->setWidgetResizable(true);
    scroll->setFrameShape(QFrame::NoFrame);
    scroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);

    QWidget* container = new QWidget();
    container->setObjectName("panelListContainer");
    container->setAttribute(Qt::WA_StyledBackground, true);
    m_listLayout = new QVBoxLayout(container);
    m_listLayout->setContentsMargins(0, 0, 0, 0);
    m_listLayout->setSpacing(2);
    m_listLayout->addStretch();

    scroll->setWidget(container);
    root->addWidget(scroll, 1);
}

void MembersPanelWidget::setFriends(const QJsonArray& friends)
{
    m_friends.clear();
    for (const QJsonValue& v : friends) {
        const QJsonObject u = v.toObject();
        PanelUser user;
        user.id = u["id"].toString();
        user.username = u["username"].toString();
        user.avatarUrl = u["avatar_url"].toString();
        user.status = u["status"].toString();
        if (user.id.isEmpty()) continue;
        m_friends.append(user);
    }
    refreshView();
}

void MembersPanelWidget::setServerMembers(const QJsonArray& members, const QString& serverId)
{
    m_serverId = serverId;
    m_serverContext = !serverId.isEmpty();
    m_members.clear();
    for (const QJsonValue& v : members) {
        const QJsonObject u = v.toObject();
        PanelUser user;
        user.id = u["id"].toString();
        user.username = u["username"].toString();
        user.avatarUrl = u["avatar_url"].toString();
        user.status = u["status"].toString();
        user.role = u["role"].toString();
        if (user.id.isEmpty()) continue;
        m_members.append(user);
    }
    m_search->setPlaceholderText(m_serverContext ? "Search members..." : "Search friends...");
    refreshView();
}

void MembersPanelWidget::clearServerContext()
{
    m_serverId.clear();
    m_serverContext = false;
    m_members.clear();
    m_search->setPlaceholderText("Search friends...");
    refreshView();
}

void MembersPanelWidget::clearAll()
{
    m_friends.clear();
    m_presence.clear();
    m_tabFriends->setChecked(true);
    clearServerContext();
}

void MembersPanelWidget::updatePresence(const QString& userId, const QString& status)
{
    if (userId.isEmpty()) return;
    m_presence[userId] = status.isEmpty() ? QStringLiteral("online") : status;
    refreshView();
}

QString MembersPanelWidget::statusOf(const PanelUser& user) const
{
    const QString live = m_presence.value(user.id);
    if (!live.isEmpty()) return live;
    return user.status.isEmpty() ? QStringLiteral("offline") : user.status;
}

bool MembersPanelWidget::isOnline(const QString& status)
{
    return status == "online" || status == "idle" || status == "dnd";
}

void MembersPanelWidget::refreshView()
{
    // Remove everything except the trailing stretch
    while (m_listLayout->count() > 1) {
        QLayoutItem* item = m_listLayout->takeAt(0);
        if (item->widget()) item->widget()->deleteLater();
        delete item;
    }

    const bool onlineTab = m_tabOnline->isChecked();

    // Friends tab: all friends. Online tab: server members when inside a
    // server, otherwise friends who are currently online.
    QVector<PanelUser> source;
    if (onlineTab && m_serverContext) {
        source = m_members;
    } else if (onlineTab) {
        for (const PanelUser& u : m_friends) {
            if (isOnline(statusOf(u))) source.append(u);
        }
    } else {
        source = m_friends;
    }

    // Search filter
    const QString query = m_search->text().trimmed();
    if (!query.isEmpty()) {
        QVector<PanelUser> filtered;
        for (const PanelUser& u : source) {
            if (u.username.contains(query, Qt::CaseInsensitive)) filtered.append(u);
        }
        source = filtered;
    }

    // Split into online / offline groups
    QVector<PanelUser> online, offline;
    for (const PanelUser& u : source) {
        if (isOnline(statusOf(u))) online.append(u);
        else offline.append(u);
    }
    auto byName = [](const PanelUser& a, const PanelUser& b) {
        return a.username.compare(b.username, Qt::CaseInsensitive) < 0;
    };
    std::sort(online.begin(), online.end(), byName);
    std::sort(offline.begin(), offline.end(), byName);

    const bool showOffline = !onlineTab || m_serverContext;

    int inserted = 0;
    auto insert = [&](QWidget* w) {
        m_listLayout->insertWidget(m_listLayout->count() - 1, w);
        ++inserted;
    };

    if (!online.isEmpty()) {
        insert(makeSection(QString("ONLINE — %1").arg(online.size())));
        for (const PanelUser& u : online) insert(makeRow(u));
    }
    if (showOffline && !offline.isEmpty()) {
        insert(makeSection(QString("OFFLINE — %1").arg(offline.size())));
        for (const PanelUser& u : offline) insert(makeRow(u));
    }

    if (inserted == 0) {
        QString hint;
        if (!query.isEmpty()) hint = "Nobody matches that search.";
        else if (onlineTab && !m_serverContext) hint = "No one is online right now.";
        else if (m_serverContext) hint = "No members to show.";
        else hint = "No friends yet — add some from the 👤 button in the sidebar.";
        insert(makeHint(hint));
    }
}

QWidget* MembersPanelWidget::makeSection(const QString& text)
{
    QLabel* label = new QLabel(text);
    label->setObjectName("panelSection");
    label->setContentsMargins(8, 10, 8, 4);
    return label;
}

QWidget* MembersPanelWidget::makeHint(const QString& text)
{
    QLabel* label = new QLabel(text);
    label->setObjectName("panelHint");
    label->setWordWrap(true);
    label->setContentsMargins(8, 12, 8, 8);
    return label;
}

QWidget* MembersPanelWidget::makeRow(const PanelUser& user)
{
    const QString status = statusOf(user);

    QWidget* row = new QWidget();
    row->setObjectName("panelRow");
    row->setAttribute(Qt::WA_StyledBackground, true);
    QHBoxLayout* lay = new QHBoxLayout(row);
    lay->setContentsMargins(8, 5, 8, 5);
    lay->setSpacing(10);

    QLabel* avatar = new QLabel();
    avatar->setFixedSize(32, 32);
    if (!user.avatarUrl.isEmpty()) {
        AvatarCache::instance().applyCircle(avatar, user.avatarUrl, 32);
    } else {
        avatar->setPixmap(initialsPixmap(user.username, 32));
    }
    lay->addWidget(avatar);

    QVBoxLayout* col = new QVBoxLayout();
    col->setSpacing(1);
    col->setContentsMargins(0, 0, 0, 0);

    QString nameText = user.username;
    if (user.role == "owner") nameText += "  👑";
    else if (user.role == "admin") nameText += "  🛡";
    QLabel* name = new QLabel(nameText);
    name->setObjectName("panelName");
    col->addWidget(name);

    QLabel* statusLabel = new QLabel();
    statusLabel->setObjectName("panelStatus");
    statusLabel->setTextFormat(Qt::RichText);
    statusLabel->setText(QString("<span style='color:%1;'>●</span> %2")
        .arg(statusColor(status), statusText(status)));
    col->addWidget(statusLabel);
    lay->addLayout(col, 1);

    if (!user.id.isEmpty() && user.id != m_currentUserId) {
        QPushButton* chatBtn = new QPushButton("💬");
        chatBtn->setObjectName("panelRowBtn");
        chatBtn->setCursor(Qt::PointingHandCursor);
        chatBtn->setToolTip("Send a message");
        const QString id = user.id;
        connect(chatBtn, &QPushButton::clicked, this, [this, id]() {
            emit messageUserRequested(id);
        });
        lay->addWidget(chatBtn);
    }

    QPushButton* menuBtn = new QPushButton("⋮");
    menuBtn->setObjectName("panelRowBtn");
    menuBtn->setCursor(Qt::PointingHandCursor);
    menuBtn->setToolTip("More");
    connect(menuBtn, &QPushButton::clicked, this, [this, user, menuBtn]() {
        QMenu menu(this);
        QAction* msg = menu.addAction("💬  Message");
        QAction* copy = menu.addAction("📋  Copy username");
        QAction* chosen = menu.exec(menuBtn->mapToGlobal(QPoint(0, menuBtn->height())));
        if (chosen == msg) emit messageUserRequested(user.id);
        else if (chosen == copy) QApplication::clipboard()->setText(user.username);
    });
    lay->addWidget(menuBtn);

    return row;
}
