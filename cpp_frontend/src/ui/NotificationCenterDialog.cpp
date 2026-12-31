#include "NotificationCenterDialog.h"
#include "../network/ApiClient.h"

#include <QVBoxLayout>
#include <QListWidget>
#include <QLabel>
#include <QPushButton>
#include <QJsonArray>
#include <QJsonObject>
#include <QJsonDocument>
#include <QDateTime>
#include <QColor>

NotificationCenterDialog::NotificationCenterDialog(ApiClient* api, QWidget* parent)
    : QDialog(parent), m_api(api)
{
    setWindowTitle("Notifications");
    setMinimumSize(480, 420);
    setStyleSheet(R"(
        QDialog { background: #313338; }
        QListWidget { background: #2b2d31; border: none; color: #dbdee1; font-size: 13px; }
        QListWidget::item { padding: 6px; border-bottom: 1px solid #3a3c42; }
        QListWidget::item:selected { background: #5865f2; }
        QPushButton { background: #4e5058; color: white; border: none; border-radius: 6px; padding: 6px 12px; }
        QPushButton:hover { background: #5d6069; }
        QLabel { color: #b5bac1; }
    )");

    QVBoxLayout* root = new QVBoxLayout(this);
    m_list = new QListWidget();
    connect(m_list, &QListWidget::itemClicked, this, [this](QListWidgetItem* item) {
        const QString channelId = item->data(Qt::UserRole).toString();
        const QString dmId = item->data(Qt::UserRole + 1).toString();
        const QString kind = item->data(Qt::UserRole + 2).toString();
        if (!channelId.isEmpty() || !dmId.isEmpty()) {
            emit jumpRequested(channelId, dmId);
            close();
        } else if (kind == "friend_request" || kind == "friend_accept") {
            emit friendRequestClicked();
            close();
        }
    });
    root->addWidget(m_list, 1);

    QHBoxLayout* btnRow = new QHBoxLayout();
    QPushButton* refreshBtn = new QPushButton("Refresh");
    connect(refreshBtn, &QPushButton::clicked, this, &NotificationCenterDialog::refresh);
    btnRow->addWidget(refreshBtn);
    btnRow->addStretch();
    QPushButton* closeBtn = new QPushButton("Close");
    connect(closeBtn, &QPushButton::clicked, this, &QDialog::close);
    btnRow->addWidget(closeBtn);
    root->addLayout(btnRow);

    refresh();
}

void NotificationCenterDialog::refresh()
{
    if (!m_api) return;
    m_api->getNotifications([this](const QJsonObject& resp, const QString& error) {
        if (!error.isEmpty()) return;
        m_list->clear();

        const QJsonArray arr = resp["notifications"].toArray();
        for (const QJsonValue& v : arr) {
            const QJsonObject n = v.toObject();
            const QString title = n["title"].toString();
            const QString body = n["body"].toString();
            const bool read = n["read"].toBool();

            QJsonObject data;
            const QJsonDocument doc = QJsonDocument::fromJson(n["data"].toString().toUtf8());
            if (doc.isObject()) data = doc.object();

            QString rowText = QString("%1  %2").arg(read ? "  " : "🔵", title);
            if (!body.isEmpty() && body != title) rowText += "\n    " + body.left(140);
            const QString ts = n["created_at"].toString();
            const QDateTime dt = QDateTime::fromString(ts, Qt::ISODateWithMs);
            if (dt.isValid()) {
                rowText += "    (" + dt.toLocalTime().toString("MM/dd hh:mm AP") + ")";
            }

            QListWidgetItem* item = new QListWidgetItem(rowText);
            if (!read) item->setForeground(QColor("#f2f3f5"));
            else item->setForeground(QColor("#949ba4"));
            item->setData(Qt::UserRole, data["channel_id"].toString());
            item->setData(Qt::UserRole + 1, data["dm_id"].toString());
            item->setData(Qt::UserRole + 2, n["type"].toString().isEmpty() ? data["kind"].toString() : n["type"].toString());
            m_list->addItem(item);
        }

        if (arr.isEmpty()) {
            QListWidgetItem* item = new QListWidgetItem("No notifications yet — mentions and friend requests show up here.");
            item->setForeground(QColor("#737b8a"));
            m_list->addItem(item);
        } else if (!m_loaded) {
            // Mark everything read once the list has been shown.
            m_api->markNotificationsRead([this](const QJsonObject&, const QString&) {
                emit unreadCleared();
            });
        }
        m_loaded = true;
    });
}
