cmake_minimum_required(VERSION 3.16)
project(ChatAppClient VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
set(CMAKE_AUTORCC ON)
set(CMAKE_AUTOUIC ON)

# The small downloadable client is classic-only (no Qt WebEngine); the
# full build includes the web shell. Both use the same ApiClient failover.
option(CHATAPP_CLASSIC_ONLY "Build the native classic client without Qt WebEngine" OFF)

# Qt6 components needed
if(CHATAPP_CLASSIC_ONLY)
    find_package(Qt6 REQUIRED COMPONENTS Core Gui Widgets Network WebSockets Sql Concurrent)
else()
    find_package(Qt6 REQUIRED COMPONENTS Core Gui Widgets Network WebSockets Sql Concurrent WebEngineWidgets)
endif()

add_executable(ChatAppClient
    src/main.cpp
    # Network
    src/network/WebSocketClient.cpp
    src/network/ApiClient.cpp
    # Headers needing moc
    src/network/MessageProtocol.h
    # UI - Auth
    src/ui/LoginWidget.cpp
    src/ui/RegisterWidget.cpp
    src/ui/AccountDialog.cpp
    # UI - Main
    src/ui/MainWindow.cpp
    src/ui/SudoDialog.cpp
    src/ui/MembersDialog.cpp
    src/ui/FriendsDialog.cpp
    src/ui/InvitesDialog.cpp
    src/ui/NotificationCenterDialog.cpp
    src/ui/SearchDialog.cpp
    src/ui/ServerSettingsDialog.cpp
    # UI - Components
    src/ui/ServerListWidget.cpp
    src/ui/ChannelListWidget.cpp
    src/ui/ChatViewWidget.cpp
    src/ui/MessageWidget.cpp
    src/ui/MembersPanelWidget.cpp
    src/ui/MembersPanelWidget.h
    # Utils
    src/utils/Settings.h
    src/utils/Settings.cpp
    src/utils/AvatarCache.cpp
    src/utils/EmojiPicker.cpp
    src/utils/MarkdownRenderer.cpp
    # Resources
    resources/resources.qrc
)

if(CHATAPP_CLASSIC_ONLY)
    target_sources(ChatAppClient PRIVATE src/ui/WebShellClassicStub.cpp)
    target_compile_definitions(ChatAppClient PRIVATE CHATAPP_CLASSIC_ONLY)
else()
    target_sources(ChatAppClient PRIVATE
        src/ui/WebShellWindow.cpp
        src/ui/WebShellWindow.h
    )
endif()

target_include_directories(ChatAppClient PRIVATE
    src
    src/network
    src/models
    src/ui
    src/utils
)

target_link_libraries(ChatAppClient PRIVATE
    Qt6::Core
    Qt6::Gui
    Qt6::Widgets
    Qt6::Network
    Qt6::WebSockets
    Qt6::Sql
    Qt6::Concurrent
)

if(NOT CHATAPP_CLASSIC_ONLY)
    target_link_libraries(ChatAppClient PRIVATE Qt6::WebEngineWidgets)
endif()

# Windows-specific settings
if(WIN32)
    set_target_properties(ChatAppClient PROPERTIES
        WIN32_EXECUTABLE TRUE
    )
    target_link_libraries(ChatAppClient PRIVATE Ole32 Shell32 Crypt32)
    # Source files contain UTF-8 (em dashes, ellipses); keep MSVC consistent.
    if(MSVC)
        target_compile_options(ChatAppClient PRIVATE /utf-8)
    endif()
    # Deploy Qt DLLs and plugins next to the executable
    find_program(WINDEPLOYQT_EXE windeployqt HINTS "${Qt6_DIR}/../../../bin")
    if(WINDEPLOYQT_EXE)
        get_filename_component(QT_PREFIX "${Qt6_DIR}/../../.." ABSOLUTE)
        add_custom_command(TARGET ChatAppClient POST_BUILD
            COMMAND "${WINDEPLOYQT_EXE}"
                --no-translations
                --no-system-d3d-compiler
                --no-opengl-sw
                "$<TARGET_FILE:ChatAppClient>"
            # lconvert.exe is not part of this Qt kit, so windeployqt cannot
            # merge translations; ship the WebEngine data files directly.
            COMMAND ${CMAKE_COMMAND} -E copy_directory
                "${QT_PREFIX}/resources"
                "$<TARGET_FILE_DIR:ChatAppClient>/resources"
            COMMAND ${CMAKE_COMMAND} -E copy_directory
                "${QT_PREFIX}/translations/qtwebengine_locales"
                "$<TARGET_FILE_DIR:ChatAppClient>/translations/qtwebengine_locales"
            COMMENT "Deploying Qt runtime with windeployqt"
        )
    endif()
endif()

# Install target
install(TARGETS ChatAppClient DESTINATION bin)
