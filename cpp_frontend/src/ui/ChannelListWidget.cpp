#include "ChannelListWidget.h"
#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QTreeWidget>
#include <QTreeWidgetItem>
#include <QLabel>
#include <QPushButton>
#include <QPainter>
#include <QFrame>
#include <QMap>
#include <QPixmap>
#include <QStringList>
#include <QMenu>
#include <QAction>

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

QPixmap circleAvatar(const QString& name, int size)
{
    QPixmap pm(size, size);
    pm.fill(Qt::transparent);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing);
    p.setBrush(QColor("#232d3f"));
    p.setPen(Qt::NoPen);
    p.drawEllipse(0, 0, size, size);
    p.setPen(nameColor(name));
    QFont f = p.font();
    f.setBold(true);
    f.setPointSize(size / 3);
    p.setFont(f);
    p.drawText(QRect(0, 0, size, size), Qt::AlignCenter,
               name.isEmpty() ? "?" : name.left(1).toUpper());
    p.end();
    return pm;
}

} // namespace

ChannelListWidget::ChannelListWidget(QWidget *parent)
    : QWidget(parent)
{
    setupUI();
}

void ChannelListWidget::setupUI()
{
    setObjectName("ChannelList");
    setAttribute(Qt::WA_StyledBackground, true);
    setFixedWidth(240);

    QVBoxLayout* root = new QVBoxLayout(this);
    root->setContentsMargins(0, 0, 0, 0);
    root->setSpacing(0);

    // ---- Server header ----
    QFrame* header = new QFrame();
    header->setObjectName("serverHeader");
    QHBoxLayout* hLay = new QHBoxLayout(header);
    hLay->setContentsMargins(16, 12, 10, 12);
    hLay->setSpacing(4);
    m_serverNameLabel = new QLabel("Select a server");
    m_serverNameLabel->setObjectName("serverName");
    hLay->addWidget(m_serverNameLabel, 1);

    // One chevron opens every server action (Discord-style dropdown).
    QPushButton* optionsBtn = new QPushButton("▾");
    optionsBtn->setObjectName("headerBtn");
    optionsBtn->setCursor(Qt::PointingHandCursor);
    optionsBtn->setToolTip("Server menu — channels, members, invites, settings");
    connect(optionsBtn, &QPushButton::clicked, this, [this, optionsBtn]() {
        showServerMenu(optionsBtn);
    });
    hLay->addWidget(optionsBtn);
    root->addWidget(header);

    // ---- Channels ----
    m_tree = new QTreeWidget();
    m_tree->setObjectName("channelTree");
    m_tree->setHeaderHidden(true);
    m_tree->setIndentation(12);
    m_tree->setRootIsDecorated(true);
    m_tree->setAnimated(true);
    m_tree->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    m_tree->setContextMenuPolicy(Qt::CustomContextMenu);
    connect(m_tree, &QTreeWidget::itemClicked, this, &ChannelListWidget::onItemClicked);
    connect(m_tree, &QTreeWidget::customContextMenuRequested, this, [this](const QPoint& pos) {
        onTreeMenu(m_tree, pos);
    });
    root->addWidget(m_tree, 1);

    // ---- DM header ----
    QFrame* dmHeader = new QFrame();
    dmHeader->setObjectName("dmHeaderFrame");
    QHBoxLayout* dmLay = new QHBoxLayout(dmHeader);
    dmLay->setContentsMargins(16, 10, 10, 6);
    dmLay->setSpacing(4);

    QLabel* dmLabel = new QLabel("DIRECT MESSAGES");
    dmLabel->setObjectName("dmHeader");
    dmLay->addWidget(dmLabel);
    dmLay->addStretch();

    QPushButton* friendsBtn = new QPushButton("👤");
    friendsBtn->setObjectName("headerBtn");
    friendsBtn->setCursor(Qt::PointingHandCursor);
    friendsBtn->setToolTip("Friends, requests and blocked users");
    connect(friendsBtn, &QPushButton::clicked, this, &ChannelListWidget::friendsClicked);
    dmLay->addWidget(friendsBtn);

    QPushButton* searchBtn = new QPushButton("🔍");
    searchBtn->setObjectName("headerBtn");
    searchBtn->setCursor(Qt::PointingHandCursor);
    searchBtn->setToolTip("Search all messages");
    connect(searchBtn, &QPushButton::clicked, this, &ChannelListWidget::searchClicked);
    dmLay->addWidget(searchBtn);

    m_bellBtn = new QPushButton("🔔");
    m_bellBtn->setObjectName("headerBtn");
    m_bellBtn->setCursor(Qt::PointingHandCursor);
    m_bellBtn->setToolTip("Notifications");
    connect(m_bellBtn, &QPushButton::clicked, this, &ChannelListWidget::notificationsClicked);
    dmLay->addWidget(m_bellBtn);

    QPushButton* newDmBtn = new QPushButton("+");
    newDmBtn->setObjectName("headerBtn");
    newDmBtn->setCursor(Qt::PointingHandCursor);
    newDmBtn->setToolTip("New direct message");
    connect(newDmBtn, &QPushButton::clicked, this, &ChannelListWidget::createDMClicked);
    dmLay->addWidget(newDmBtn);
    root->addWidget(dmHeader);

    // ---- DM list ----
    m_dmTree = new QTreeWidget();
    m_dmTree->setObjectName("channelTree");
    m_dmTree->setHeaderHidden(true);
    m_dmTree->setIndentation(0);
    m_dmTree->setRootIsDecorated(false);
    m_dmTree->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    m_dmTree->setVerticalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    m_dmTree->setSizeAdjustPolicy(QAbstractScrollArea::AdjustToContents);
    m_dmTree->setMaximumHeight(200);
    m_dmTree->setVisible(false);
    m_dmTree->setContextMenuPolicy(Qt::CustomContextMenu);
    connect(m_dmTree, &QTreeWidget::itemClicked, this, &ChannelListWidget::onItemClicked);
    connect(m_dmTree, &QTreeWidget::customContextMenuRequested, this, [this](const QPoint& pos) {
        onTreeMenu(m_dmTree, pos);
    });
    root->addWidget(m_dmTree);

    // ---- User footer ----
    QFrame* footer = new QFrame();
    footer->setObjectName("userFooter");
    footer->setAttribute(Qt::WA_StyledBackground, true);
    QHBoxLayout* fLay = new QHBoxLayout(footer);
    fLay->setContentsMargins(10, 8, 8, 8);
    fLay->setSpacing(8);

    m_avatarLabel = new QLabel();
    m_avatarLabel->setFixedSize(30, 30);
    m_avatarLabel->setPixmap(circleAvatar("", 30));
    fLay->addWidget(m_avatarLabel);

    QVBoxLayout* nameCol = new QVBoxLayout();
    nameCol->setSpacing(0);
    nameCol->setContentsMargins(0, 0, 0, 0);
    m_userLabel = new QLabel("Not signed in");
    m_userLabel->setObjectName("footerUser");
    nameCol->addWidget(m_userLabel);
    m_statusLabel = new QLabel("Offline");
    m_statusLabel->setObjectName("footerStatus");
    nameCol->addWidget(m_statusLabel);
    fLay->addLayout(nameCol, 1);

    QPushButton* settingsBtn = new QPushButton("⚙");
    settingsBtn->setObjectName("footerBtn");
    settingsBtn->setCursor(Qt::PointingHandCursor);
    settingsBtn->setToolTip("Account settings & two-factor authentication");
    connect(settingsBtn, &QPushButton::clicked, this, &ChannelListWidget::settingsClicked);
    fLay->addWidget(settingsBtn);

    QPushButton* logoutBtn = new QPushButton("🚪");
    logoutBtn->setObjectName("footerBtn");
    logoutBtn->setCursor(Qt::PointingHandCursor);
    logoutBtn->setToolTip("Log out");
    connect(logoutBtn, &QPushButton::clicked, this, &ChannelListWidget::logoutClicked);
    fLay->addWidget(logoutBtn);

    root->addWidget(footer);
}

void ChannelListWidget::setServerName(const QString& name)
{
    m_serverNameLabel->setText(name);
}

void ChannelListWidget::setUser(const QString& username, const QString& status)
{
    m_userLabel->setText(username.isEmpty() ? "Not signed in" : username);
    m_statusLabel->setTextFormat(Qt::RichText);
    const QString color = (status.compare("Online", Qt::CaseInsensitive) == 0) ? "#23a55a" : "#80848e";
    m_statusLabel->setText(QString("<span style='color:%1;'>●</span> %2").arg(color, status));
    m_avatarLabel->setPixmap(circleAvatar(username, 30));
}

void ChannelListWidget::setChannels(const QVector<Channel>& channels)
{
    m_channels = channels;
    m_tree->clear();

    if (channels.isEmpty()) return;

    // First pass: collect categories
    QStringList categoryOrder;
    QMap<QString, QString> categoryNames;
    for (const Channel& ch : channels) {
        if (ch.type == ChannelType::Category) {
            categoryOrder.append(ch.id);
            categoryNames[ch.id] = ch.name;
        }
    }

    // Second pass: group channels under their category
    QMap<QString, QVector<Channel>> children;
    QVector<Channel> topLevel;
    for (const Channel& ch : channels) {
        if (ch.type == ChannelType::Category) continue;
        if (!ch.parentId.isEmpty() && categoryNames.contains(ch.parentId)) {
            children[ch.parentId].append(ch);
        } else {
            topLevel.append(ch);
        }
    }

    // Render categories with their children
    for (const QString& catId : categoryOrder) {
        QTreeWidgetItem* catItem = addSectionHeader(categoryNames[catId].toUpper());
        catItem->setData(0, Qt::UserRole, catId);
        catItem->setData(0, Qt::UserRole + 1, "category");

        for (const Channel& ch : children.value(catId)) {
            addChannelItem(ch, catItem);
        }
    }

    // Top-level channels are grouped into TEXT CHANNELS / VOICE CHANNELS
    // sections, like Discord.
    QVector<Channel> topText, topVoice;
    for (const Channel& ch : topLevel) {
        if (ch.type == ChannelType::Voice) topVoice.append(ch);
        else topText.append(ch);
    }

    if (!topText.isEmpty()) {
        QTreeWidgetItem* headerItem = addSectionHeader("TEXT CHANNELS");
        for (const Channel& ch : topText) addChannelItem(ch, headerItem);
    }
    if (!topVoice.isEmpty()) {
        QTreeWidgetItem* headerItem = addSectionHeader("VOICE CHANNELS");
        for (const Channel& ch : topVoice) addChannelItem(ch, headerItem);
    }
}

QTreeWidgetItem* ChannelListWidget::addSectionHeader(const QString& text)
{
    QTreeWidgetItem* item = new QTreeWidgetItem(m_tree);
    item->setData(0, Qt::UserRole + 1, "header");
    item->setFlags(Qt::ItemIsEnabled);
    item->setExpanded(true);
    item->setSizeHint(0, QSize(0, 28));
    m_tree->setItemWidget(item, 0, makeHeaderRow(text));
    return item;
}

QWidget* ChannelListWidget::makeHeaderRow(const QString& text)
{
    QWidget* row = new QWidget();
    row->setAttribute(Qt::WA_TranslucentBackground, true);
    QHBoxLayout* lay = new QHBoxLayout(row);
    lay->setContentsMargins(0, 0, 8, 0);
    lay->setSpacing(0);

    QLabel* label = new QLabel(text);
    label->setObjectName("channelHeaderLabel");
    lay->addWidget(label);
    lay->addStretch();

    QPushButton* addBtn = new QPushButton("＋");
    addBtn->setObjectName("categoryAddBtn");
    addBtn->setCursor(Qt::PointingHandCursor);
    addBtn->setToolTip("Create a channel");
    connect(addBtn, &QPushButton::clicked, this, &ChannelListWidget::createChannelClicked);
    lay->addWidget(addBtn);
    return row;
}

void ChannelListWidget::showServerMenu(QPushButton* from)
{
    QMenu menu(this);
    QAction* createChannel = menu.addAction("➕  Create channel");
    QAction* members = menu.addAction("👥  Members");
    QAction* invite = menu.addAction("🔗  Invite people");
    QAction* settings = nullptr;
    if (m_serverSettingsVisible) {
        menu.addSeparator();
        settings = menu.addAction("⚙  Server settings");
    }
    menu.addSeparator();
    QAction* leave = menu.addAction("🚪  Leave server");

    QAction* chosen = menu.exec(from->mapToGlobal(QPoint(0, from->height() + 4)));
    if (!chosen) return;
    if (chosen == createChannel) emit createChannelClicked();
    else if (chosen == members) emit membersClicked();
    else if (chosen == invite) emit inviteClicked();
    else if (settings && chosen == settings) emit serverSettingsClicked();
    else if (chosen == leave) emit leaveServerClicked();
}

void ChannelListWidget::addChannelItem(const Channel& ch, QTreeWidgetItem* parent)
{
    QTreeWidgetItem* item = parent ? new QTreeWidgetItem(parent) : new QTreeWidgetItem();
    QString icon = (ch.type == ChannelType::Voice) ? "🔊"
                 : (ch.type == ChannelType::Announcement ? "📢" : "#");
    QString text = QString("%1   %2").arg(icon, ch.name);
    if (m_lockedChats.contains("ch:" + ch.id)) {
        text = "🔒 " + text;
    }
    item->setText(0, text);
    item->setData(0, Qt::UserRole, ch.id);
    item->setData(0, Qt::UserRole + 1, "channel");
    item->setToolTip(0, ch.topic.isEmpty() ? ch.name : ch.topic);
    item->setSizeHint(0, QSize(0, 32));

    if (ch.unreadCount > 0) {
        text += QString("   · %1").arg(ch.unreadCount);
        item->setText(0, text);
        QFont f = item->font(0);
        f.setBold(true);
        item->setFont(0, f);
        item->setForeground(0, QColor("#ffffff"));
    }

    if (!parent) m_tree->addTopLevelItem(item);
}

void ChannelListWidget::setDMs(const QVector<DM>& dms, const QString& currentUserId)
{
    m_dms = dms;
    m_dmUserId = currentUserId;
    m_dmTree->clear();

    for (const DM& dm : dms) {
        QTreeWidgetItem* item = new QTreeWidgetItem();
        QString name = dm.displayName(currentUserId);
        if (dm.unreadCount > 0) name += QString("  • %1").arg(dm.unreadCount);
        const bool locked = m_lockedChats.contains("dm:" + dm.id);
        item->setText(0, (locked ? "🔒  " : "💬  ") + name);
        item->setData(0, Qt::UserRole, dm.id);
        item->setData(0, Qt::UserRole + 1, "dm");
        item->setSizeHint(0, QSize(0, 30));
        m_dmTree->addTopLevelItem(item);
    }

    m_dmTree->setVisible(!dms.isEmpty());
}

void ChannelListWidget::setLockedChats(const QSet<QString>& chatKeys)
{
    if (m_lockedChats == chatKeys) return;
    m_lockedChats = chatKeys;
    // Re-render both trees so the 🔒 markers match the new state.
    setChannels(m_channels);
    setDMs(m_dms, m_dmUserId);
}

void ChannelListWidget::setNotificationCount(int unread)
{
    if (!m_bellBtn) return;
    if (unread <= 0) {
        m_bellBtn->setText("🔔");
        m_bellBtn->setStyleSheet("");
        m_bellBtn->setToolTip("Notifications");
        return;
    }
    m_bellBtn->setText(QString("🔔%1").arg(unread > 9 ? "+" : QString::number(unread)));
    m_bellBtn->setStyleSheet("color: #ff6b6b; font-size: 10px;");
    m_bellBtn->setToolTip(QString("%1 unread notification(s)").arg(unread));
}

void ChannelListWidget::setServerSettingsVisible(bool visible)
{
    // The server-settings entry lives in the server dropdown menu now;
    // visibility is decided when the menu is built.
    m_serverSettingsVisible = visible;
}

void ChannelListWidget::onTreeMenu(QTreeWidget* tree, const QPoint& pos)
{
    QTreeWidgetItem* item = tree->itemAt(pos);
    if (!item) return;

    const QString id = item->data(0, Qt::UserRole).toString();
    const QString kind = item->data(0, Qt::UserRole + 1).toString();
    QString chatKey;
    if (kind == "channel") chatKey = "ch:" + id;
    else if (kind == "dm") chatKey = "dm:" + id;
    else return;  // categories have no menu

    const bool locked = m_lockedChats.contains(chatKey);

    QMenu menu(this);
    QAction* lockAction = menu.addAction(locked ? "🔓  Unlock chat" : "🔒  Lock chat");
    lockAction->setToolTip("Opening a locked chat asks for 2FA once, then stays open for 20 minutes");
    QAction* clearAction = menu.addAction("🧹  Clear chat");
    clearAction->setToolTip("Hides the messages for you only — nobody else is affected");

    QAction* chosen = menu.exec(tree->viewport()->mapToGlobal(pos));
    if (!chosen) return;
    if (chosen == lockAction) emit chatActionRequested(chatKey, locked ? "unlock" : "lock");
    else if (chosen == clearAction) emit chatActionRequested(chatKey, "clear");
}

void ChannelListWidget::onItemClicked(QTreeWidgetItem* item, int column)
{
    Q_UNUSED(column);
    QString id = item->data(0, Qt::UserRole).toString();
    QString type = item->data(0, Qt::UserRole + 1).toString();

    if (type == "channel") {
        emit channelSelected(id);
    } else if (type == "dm") {
        emit dmSelected(id);
    }
}

void ChannelListWidget::selectChannel(const QString& channelId)
{
    for (int i = 0; i < m_tree->topLevelItemCount(); ++i) {
        QTreeWidgetItem* top = m_tree->topLevelItem(i);
        if (top->data(0, Qt::UserRole).toString() == channelId) {
            m_tree->setCurrentItem(top);
            return;
        }
        for (int j = 0; j < top->childCount(); ++j) {
            if (top->child(j)->data(0, Qt::UserRole).toString() == channelId) {
                m_tree->setCurrentItem(top->child(j));
                top->setExpanded(true);
                return;
            }
        }
    }
}

QString ChannelListWidget::selectedChannelId() const
{
    if (m_tree->currentItem()) return m_tree->currentItem()->data(0, Qt::UserRole).toString();
    return "";
}

void ChannelListWidget::updateUnread(const QString& channelId, int count)
{
    for (int i = 0; i < m_tree->topLevelItemCount(); ++i) {
        QTreeWidgetItem* top = m_tree->topLevelItem(i);
        if (top->data(0, Qt::UserRole).toString() == channelId) {
            QString base = top->text(0).section("•", 0, 0).trimmed();
            if (count > 0) top->setText(0, base + QString("  • %1").arg(count));
            else top->setText(0, base);
            return;
        }
        for (int j = 0; j < top->childCount(); ++j) {
            QTreeWidgetItem* child = top->child(j);
            if (child->data(0, Qt::UserRole).toString() == channelId) {
                QString base = child->text(0).section("•", 0, 0).trimmed();
                if (count > 0) child->setText(0, base + QString("  • %1").arg(count));
                else child->setText(0, base);
                return;
            }
        }
    }
}
