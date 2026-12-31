#ifndef SERVERLISTWIDGET_H
#define SERVERLISTWIDGET_H

#include <QWidget>
#include <QVector>
#include "../models/Server.h"

class QListWidget;
class QListWidgetItem;

class ServerListWidget : public QWidget
{
    Q_OBJECT

public:
    explicit ServerListWidget(QWidget *parent = nullptr);

    void setServers(const QVector<Server>& servers);
    void addServer(const Server& server);
    void removeServer(const QString& serverId);
    void selectServer(const QString& serverId);
    QString selectedServerId() const;

signals:
    void serverSelected(const QString& serverId);
    void addServerClicked();

private slots:
    void onItemClicked(QListWidgetItem* item);

private:
    void setupUI();
    QListWidget* m_list;
};

#endif