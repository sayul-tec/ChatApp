#ifndef CHANNELLISTWIDGET_H
#define CHANNELLISTWIDGET_H

#include <QWidget>
#include <QVector>
#include <QSet>
#include "../models/Channel.h"
#include "../models/DM.h"
#include "../models/User.h"

class QTreeWidget;
class QTreeWidgetItem;
class QLabel;
class QPushButton;
class QPoint;

class ChannelListWidget : public QWidget
{
    Q_OBJECT

public:
    explicit ChannelListWidget(QWidget *parent = nullptr);

    void setServerName(const QString& name);
    void setUser(const QString& username, const QString& status = "Online");
    void setChannels(const QVector<Channel>& channels);
    void setDMs(const QVector<DM>& dms, const QString& currentUserId);
    void setLockedChats(const QSet<QString>& chatKeys);  // "ch:<id>" / "dm:<id>"
    void updateUnread(const QString& channelId, int count);
    void selectChannel(const QString& channelId);
    QString selectedChannelId() const;
    // Unread notification count shown on the 🔔 button in the DM header.
    void setNotificationCount(int unread);
    // Shows/hides the server-settings gear (visible only for the owner).
    void setServerSettingsVisible(bool visible);

signals:
    void channelSelected(const QString& channelId);
    void dmSelected(const QString& dmId);
    void createChannelClicked();
    void createDMClicked();
    void leaveServerClicked();
    void membersClicked();
    void inviteClicked();
    void friendsClicked();
    void searchClicked();
    void notificationsClicked();
    void serverSettingsClicked();
    // Lock / unlock / clear requested from a right-click menu. chatKey is
    // "ch:<channel id>" or "dm:<dm id>", action is lock|unlock|clear.
    void chatActionRequested(const QString& chatKey, const QString& action);
    void settingsClicked();
    void logoutClicked();

private slots:
    void onItemClicked(QTreeWidgetItem* item, int column);
    void showServerMenu(QPushButton* from);

private:
    void setupUI();
    void addChannelItem(const Channel& ch, QTreeWidgetItem* parent = nullptr);
    QTreeWidgetItem* addSectionHeader(const QString& text);
    QWidget* makeHeaderRow(const QString& text);
    void onTreeMenu(QTreeWidget* tree, const QPoint& pos);

    QTreeWidget* m_tree = nullptr;
    QTreeWidget* m_dmTree = nullptr;
    QLabel* m_serverNameLabel = nullptr;
    QLabel* m_avatarLabel = nullptr;
    QLabel* m_userLabel = nullptr;
    QLabel* m_statusLabel = nullptr;
    QPushButton* m_bellBtn = nullptr;
    bool m_serverSettingsVisible = false;
    QVector<Channel> m_channels;
    QVector<DM> m_dms;
    QString m_dmUserId;
    QSet<QString> m_lockedChats;
};

#endif // CHANNELLISTWIDGET_H
