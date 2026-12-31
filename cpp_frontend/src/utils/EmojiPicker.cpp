#include "EmojiPicker.h"
#include <QLineEdit>
#include <QTableWidget>
#include <QTableWidgetItem>
#include <QTabWidget>
#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QHeaderView>
#include <QSettings>
#include <QScroller>

EmojiPicker::EmojiPicker(QWidget *parent)
    : QWidget(parent)
{
    setObjectName("EmojiPicker");
    setAttribute(Qt::WA_StyledBackground, true);
    setupUI();
    populateEmojis();
}

void EmojiPicker::setupUI()
{
    QVBoxLayout* layout = new QVBoxLayout(this);
    layout->setContentsMargins(8, 8, 8, 8);
    layout->setSpacing(8);

    // Search bar
    m_searchEdit = new QLineEdit();
    m_searchEdit->setObjectName("emojiSearch");
    m_searchEdit->setPlaceholderText("Search emoji...");
    m_searchEdit->setClearButtonEnabled(true);
    connect(m_searchEdit, &QLineEdit::textChanged, this, &EmojiPicker::onSearchTextChanged);
    layout->addWidget(m_searchEdit);

    // Tabs
    m_tabWidget = new QTabWidget();
    m_tabWidget->setObjectName("emojiTabs");
    m_tabWidget->setDocumentMode(true);
    layout->addWidget(m_tabWidget);

    // Frequently used
    QSettings settings("net_fix.co", "ChatApp");
    m_frequentlyUsed = settings.value("frequently_used_emojis").toStringList();
    if (m_frequentlyUsed.isEmpty()) {
        m_frequentlyUsed = {"😀","😂","😍","🔥","👍","❤️","🎉","😎","🤔","😢","👏","🙌","✅","❌","⭐","💯"};
    }
}

void EmojiPicker::populateEmojis()
{
    m_emojiCategories = {
        {"Smileys", {"😀","😃","😄","😁","😅","😂","🤣","😊","😇","🙂","😉","😌","😍","🥰","😘","😗","😙","😚","😋","😛","😜","🤪","😝","🤑","🤗","🤭","🤫","🤔","🤐","🤨","😐","😑","😶","😏","😒","🙄","😬","😮","😴","🤤","😪","😵","🤯","🤠","🥳","😎","🤓","🧐","😕","😟","🙁","☹️","😮","😯","😲","😳","🥺","😦","😧","😨","😰","😥","😢","😭","😱","😖","😣","😞","😓","😩","😫","🥱","😤","😡","😠","🤬","😈","👿","💀","☠️","💩","🤡","👹","👺","👻","👽","👾","🤖"}},
        {"Gestures", {"👍","👎","👌","✌️","🤞","🤟","🤘","🤙","👈","👉","👆","👇","☝️","✋","🤚","🖐️","🖖","👋","🤝","👏","🙌","👐","🤲","🤜","🤛","✊","👊","👎","🙌","🫶","🫡","🫰","🫱","🫲","🫳","🫴","🤌","🤏","💪","🦾","🦿","🦵","🦶","👂","👃","🧠","🫀","🫁","🦷","🦴","👀","👁️","👅","👄"}},
        {"Hearts", {"❤️","🧡","💛","💚","💙","💜","🖤","🤍","🤎","💔","❣️","💕","💞","💓","💗","💖","💘","💝","💟","♥️","💌","💋","🫀","🌹","💐","🌷","🌺","🌸","💮","🏵️"}},
        {"Nature", {"🐶","🐱","🐭","🐹","🐰","🦊","🐻","🐼","🐨","🐯","🦁","🐮","🐷","🐽","🐸","🐵","🙈","🙉","🙊","🐒","🐔","🐧","🐦","🐤","🐣","🦆","🦅","🦉","🦇","🐺","🐗","🐴","🦄","🐝","🪱","🐛","🦋","🐌","🐞","🐜","🪰","🪲","🪳","🦟","🦗","🕷️","🦂","🐢","🐍","🦎","🦖","🦕","🐙","🦑","🦐","🦞","🦀","🐡","🐠","🐟","🐬","🐳","🐋","🦈","🐊","🐅","🐆","🦓","🦍","🦧","🐘","🦛","🦏","🐪","🐫","🦒","🦘","🐃","🐂","🐄","🐎","🐖","🐏","🐑","🦙","🐐","🦌","🐕","🐩","🦮","🐕‍🦺","🐈","🐓","🦃","🦤","🦚","🦜","🦢","🦩","🕊️","🐇","🦝","🦨","🦡","🦫","🦦","🦥","🐁","🐀","🐿️","🦔"}},
        {"Food", {"🍎","🍐","🍊","🍋","🍌","🍉","🍇","🍓","🫐","🍈","🍒","🍑","🥭","🍍","🥥","🥝","🍅","🍆","🥑","🥦","🥬","🥒","🌶️","🫑","🌽","🥕","🫒","🧄","🧅","🥔","🍞","🥐","🥖","🥨","🧀","🥚","🍳","🥞","🧇","🥓","🍔","🍟","🍕","🌭","🥪","🌮","🌯","🫔","🥙","🧆","🥚","🍳","🥘","🍲","🫕","🥣","🥗","🍿","🧈","🥜","🫘","🌰","🍯","🥐","🧃","🧋","🍼","🥛","☕","🍵","🧉","🍺","🍻","🥂","🍷","🥃","🍸","🍹","🧃","🥤","🫖","☕"}},
        {"Activities", {"⚽","🏀","🏈","⚾","🎾","🏐","🏉","🎱","🏓","🏸","🥅","🏒","🏑","🏏","🪃","🥍","⛳","🏹","🎣","🥊","🥋","🎽","🛹","🛼","🛷","⛸️","🥌","🎿","⛷️","🏂","🪂","🏋️","🤸","🤼","🤽","🤾","🏌️","🧗","🚴","🚵","🏇","⛷️","🏄","🏊","🤽","🚣","🧗","🚵","🚴","🏟️","🎪","🎭","🎨","🎬","🎤","🎧","🎼","🎹","🥁","🪘","🎷","🎺","🎸","🪕","🎻","🎲","♟️","🎯","🎳","🎮","🕹️","🎰","🧩"}},
        {"Objects", {"⌚","📱","💻","⌨️","🖥️","🖱️","🖨️","🖱️","🖲️","💾","💿","📀","📼","📷","📸","📹","🎥","📽️","🎞️","📞","☎️","📟","📠","📺","📻","🎙️","⏱️","⏰","⌚","⏳","🔔","🔕","📢","📣","💡","🔦","🕯️","🪔","🧯","🛢️","💸","💵","💴","💶","💷","💰","💳","🪪","⚖️","🪜","🧰","🪛","🔧","🔨","⚒️","🛠️","⛏️","🪚","🔩","⚙️","🧱","⛓️","🧲","🔫","💣","🪃","🔪","🗡️","⚔️","🛡️","🚬","⚰️","🪦","⚱️","🏺","🔮","📿","🧿","💈","⚗️","🔭","🔬","🕳️","🩹","🩺","🩻","🩼","💊","💉","🩸","🧬","🦠","🧫","🧪","🌡️","🧹","🪠","🧺","🧻","🚽","🪣","🧼","🪥","🧽","🪣","🧴","🔑","🗝️","🚪","🪑","🛋️","🛏️","🛌","🧸","🖼️","🪞","🪟","🛒","🎁","🎈","🎀","🪄","🪅","🎉","🎊"}},
        {"Symbols", {"❤️","🧡","💛","💚","💙","💜","🖤","🤍","🤎","💔","❣️","💕","💞","💓","💗","💖","💘","💝","💟","♥️","⭐","🌟","✨","💫","🎆","🎇","🔥","💯","💢","💥","💦","💨","🕉️","☮️","✝️","☪️","🔯","☸️","✡️","🔯","🕎","☯️","☦️","🛐","⛎","♈","♉","♊","♋","♌","♍","♎","♏","♐","♑","♒","♓","🆔","⚛️","🉑","☢️","☣️","📴","📳","🈶","🈚","🈸","🈺","🈷️","✴️","🆚","💮","🉐","㊙️","㊗️","🈴","🈵","🈹","🈲","🅰️","🅱️","🆎","🆑","🅾️","🆘","❌","⭕","🛑","⛔","📛","🚫","💯","💢","♨️","🚷","🚯","🚳","🚱","🔞","📵","🚭","❗","❓","⚠️","☢️","☣️","⚡","🚱","🔯"}}
    };

    // Frequently used tab
    QTableWidget* freqTable = new QTableWidget(0, 8);
    freqTable->setObjectName("emojiTable");
    freqTable->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    freqTable->verticalHeader()->setVisible(false);
    freqTable->horizontalHeader()->setVisible(false);
    freqTable->setShowGrid(false);
    freqTable->setSelectionMode(QAbstractItemView::NoSelection);
    connect(freqTable, &QTableWidget::cellClicked, this, &EmojiPicker::onEmojiClicked);
    m_categoryTables["Frequently Used"] = freqTable;
    m_tabWidget->addTab(freqTable, "⭐");

    // Populate frequently used
    freqTable->setRowCount((m_frequentlyUsed.size() + 7) / 8);
    int row = 0, col = 0;
    for (const QString& emoji : m_frequentlyUsed) {
        QTableWidgetItem* item = new QTableWidgetItem(emoji);
        item->setData(Qt::UserRole, emoji);
        item->setTextAlignment(Qt::AlignCenter);
        freqTable->setItem(row, col, item);
        if (++col >= 8) { col = 0; ++row; }
    }

    // Category tabs
    QMap<QString, QString> tabIcons = {
        {"Smileys","😀"},{"Gestures","👍"},{"Hearts","❤️"},{"Nature","🐶"},
        {"Food","🍎"},{"Activities","⚽"},{"Objects","⌚"},{"Symbols","💯"}
    };

    for (auto it = m_emojiCategories.begin(); it != m_emojiCategories.end(); ++it) {
        QTableWidget* table = new QTableWidget(0, 8);
        table->setObjectName("emojiTable");
        table->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
        table->verticalHeader()->setVisible(false);
        table->horizontalHeader()->setVisible(false);
        table->setShowGrid(false);
        table->setSelectionMode(QAbstractItemView::NoSelection);
        table->setVerticalScrollMode(QAbstractItemView::ScrollPerPixel);
        QScroller::grabGesture(table, QScroller::LeftMouseButtonGesture);
        connect(table, &QTableWidget::cellClicked, this, &EmojiPicker::onEmojiClicked);
        m_categoryTables[it.key()] = table;

        int r = 0, c = 0;
        table->setRowCount((it.value().size() + 7) / 8);
        for (const QString& emoji : it.value()) {
            QTableWidgetItem* item = new QTableWidgetItem(emoji);
            item->setData(Qt::UserRole, emoji);
            item->setData(Qt::UserRole + 1, it.key());
            item->setTextAlignment(Qt::AlignCenter);
            table->setItem(r, c, item);
            if (++c >= 8) { c = 0; ++r; }
        }

        // Set column widths
        for (int i = 0; i < 8; i++) {
            table->setColumnWidth(i, 42);
        }
        table->setRowHeight(0, 42);

        m_tabWidget->addTab(table, tabIcons.value(it.key(), it.key().left(1)));
    }

    // Set row heights
    freqTable->setRowHeight(0, 42);
    for (int i = 0; i < 8; i++) freqTable->setColumnWidth(i, 42);
}

void EmojiPicker::onEmojiClicked(int row, int column)
{
    QTableWidget* table = qobject_cast<QTableWidget*>(sender());
    if (!table) return;

    QTableWidgetItem* item = table->item(row, column);
    if (!item) return;

    QString emoji = item->data(Qt::UserRole).toString();
    addToFrequentlyUsed(emoji);

    if (m_targetInput) {
        m_targetInput->insert(emoji);
    }
    emit emojiSelected(emoji);
}

void EmojiPicker::onTabChanged(int index)
{
    m_searchEdit->clear();
}

void EmojiPicker::onSearchTextChanged(const QString& text)
{
    for (auto it = m_categoryTables.begin(); it != m_categoryTables.end(); ++it) {
        QTableWidget* table = it.value();
        int rows = table->rowCount();
        for (int r = 0; r < rows; ++r) {
            bool anyMatch = text.isEmpty();
            if (!anyMatch) {
                for (int c = 0; c < table->columnCount(); ++c) {
                    QTableWidgetItem* item = table->item(r, c);
                    if (item && item->data(Qt::UserRole).toString().contains(text, Qt::CaseInsensitive)) {
                        anyMatch = true;
                        break;
                    }
                }
            }
            table->setRowHidden(r, !anyMatch);
        }
    }
}

void EmojiPicker::setTargetInput(QLineEdit* input)
{
    m_targetInput = input;
}

QStringList EmojiPicker::getFrequentlyUsed() const
{
    return m_frequentlyUsed;
}

void EmojiPicker::addToFrequentlyUsed(const QString& emoji)
{
    m_frequentlyUsed.removeAll(emoji);
    m_frequentlyUsed.prepend(emoji);
    while (m_frequentlyUsed.size() > 32) m_frequentlyUsed.removeLast();

    QSettings settings("net_fix.co", "ChatApp");
    settings.setValue("frequently_used_emojis", m_frequentlyUsed);
}