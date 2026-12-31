#ifndef SEARCHDIALOG_H
#define SEARCHDIALOG_H

#include <QDialog>
#include <functional>

class WebSocketClient;
class QLineEdit;
class QListWidget;

// Global message search: finds messages across every channel and DM.
class SearchDialog : public QDialog
{
    Q_OBJECT

public:
    explicit SearchDialog(WebSocketClient* ws, QWidget* parent = nullptr);

    // Turns (channelId, dmId) into a human-readable place ("#general — MyServer"
    // or "DM with Bob") for the result rows.
    void setContextResolver(std::function<QString(const QString&, const QString&)> resolver);

    // Pre-fills the query box and runs the search right away.
    void prefill(const QString& query);

signals:
    void jumpRequested(const QString& channelId, const QString& dmId, const QString& messageId);

private:
    void runSearch();
    void onResult(const QJsonObject& msg);

    WebSocketClient* m_ws = nullptr;
    QLineEdit* m_queryEdit = nullptr;
    QListWidget* m_results = nullptr;
    std::function<QString(const QString&, const QString&)> m_resolver;
};

#endif // SEARCHDIALOG_H
