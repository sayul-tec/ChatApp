#include "SearchDialog.h"
#include "../network/WebSocketClient.h"

#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QLineEdit>
#include <QListWidget>
#include <QPushButton>
#include <QLabel>
#include <QJsonArray>
#include <QDateTime>
#include <QColor>

SearchDialog::SearchDialog(WebSocketClient* ws, QWidget* parent)
    : QDialog(parent), m_ws(ws)
{
    setWindowTitle("Search messages");
    setMinimumSize(560, 460);
    setStyleSheet(R"(
        QDialog { background: #313338; }
        QLineEdit { background: #1e1f22; border: 1px solid #3a3c42; border-radius: 6px;
                    color: #dbdee1; padding: 8px; font-size: 14px; }
        QListWidget { background: #2b2d31; border: none; color: #dbdee1; font-size: 13px; }
        QListWidget::item { padding: 6px; border-bottom: 1px solid #3a3c42; }
        QListWidget::item:selected { background: #5865f2; }
        QPushButton { background: #5865f2; color: white; border: none; border-radius: 6px; padding: 8px 14px; }
        QPushButton:hover { background: #4752c4; }
        QLabel { color: #949ba4; font-size: 12px; }
    )");

    QVBoxLayout* root = new QVBoxLayout(this);

    QHBoxLayout* top = new QHBoxLayout();
    m_queryEdit = new QLineEdit();
    m_queryEdit->setPlaceholderText("Search all your channels and DMs…");
    connect(m_queryEdit, &QLineEdit::returnPressed, this, &SearchDialog::runSearch);
    top->addWidget(m_queryEdit, 1);
    QPushButton* searchBtn = new QPushButton("Search");
    connect(searchBtn, &QPushButton::clicked, this, &SearchDialog::runSearch);
    top->addWidget(searchBtn);
    root->addLayout(top);

    m_results = new QListWidget();
    connect(m_results, &QListWidget::itemClicked, this, [this](QListWidgetItem* item) {
        emit jumpRequested(item->data(Qt::UserRole).toString(),
                           item->data(Qt::UserRole + 1).toString(),
                           item->data(Qt::UserRole + 2).toString());
        close();
    });
    root->addWidget(m_results, 1);

    root->addWidget(new QLabel("Tip: press Enter in the search box. Click a result to jump there."));

    m_queryEdit->setFocus();
}

void SearchDialog::setContextResolver(std::function<QString(const QString&, const QString&)> resolver)
{
    m_resolver = std::move(resolver);
}

void SearchDialog::prefill(const QString& query)
{
    m_queryEdit->setText(query);
    runSearch();
}

void SearchDialog::runSearch()
{
    const QString query = m_queryEdit->text().trimmed();
    if (query.isEmpty() || !m_ws || !m_ws->isConnected()) return;

    m_results->clear();
    m_results->addItem("Searching…");

    // Empty channel id = search everything (channels + DMs).
    m_ws->sendRequest(Protocol::Messages::makeMessageSearch("", query, 50),
        [this](const Protocol::BaseMessage& resp) {
            m_results->clear();
            if (resp.type == Protocol::MessageType::Error) {
                m_results->addItem("Search failed: " + resp.payload["message"].toString());
                return;
            }
            const QJsonArray messages = resp.payload["messages"].toArray();
            for (const QJsonValue& v : messages) {
                onResult(v.toObject());
            }
            if (messages.isEmpty()) {
                QListWidgetItem* item = new QListWidgetItem("No messages matched.");
                item->setForeground(QColor("#737b8a"));
                m_results->addItem(item);
            }
        });
}

void SearchDialog::onResult(const QJsonObject& msg)
{
    const QString channelId = msg["channel_id"].toString();
    const QString dmId = msg["dm_id"].toString();
    const QString messageId = msg["id"].toString();
    const QString author = msg["author_name"].toString();
    const QString content = msg["content"].toString();
    const QDateTime when = QDateTime::fromString(msg["created_at"].toString(), Qt::ISODateWithMs);

    QString where;
    if (m_resolver) where = m_resolver(channelId, dmId);
    if (where.isEmpty()) where = channelId.isEmpty() ? "a DM" : "#channel";

    QString text = QString("%1  •  %2\n    %3")
        .arg(author.isEmpty() ? "Unknown" : author, where,
             content.isEmpty() ? "📎 (attachment)" : content.left(120));
    if (when.isValid()) text += "    (" + when.toLocalTime().toString("MM/dd hh:mm AP") + ")";

    QListWidgetItem* item = new QListWidgetItem(text);
    item->setData(Qt::UserRole, channelId);
    item->setData(Qt::UserRole + 1, dmId);
    item->setData(Qt::UserRole + 2, messageId);
    m_results->addItem(item);
}
