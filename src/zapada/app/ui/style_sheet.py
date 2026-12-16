"""The application style sheet (QSS), built from the design tokens of `theme` each time the theme or the data palette
changes."""
from __future__ import annotations

from PySide6.QtWidgets import QWidget

from zapada.app.ui import theme
from zapada.app.ui.theme import (
    ACCENT,
    ACCENT_HOVER,
    ACCENT_PRESSED,
    ACCENT_SOFT,
    ACCENT_TEXT,
    BACKGROUND,
    BORDER,
    BORDER_STRONG,
    DANGER,
    FONT_FAMILY,
    FONT_SIZE,
    FONT_SIZE_CAPTION,
    FONT_SIZE_SMALL,
    FONT_SIZE_TITLE,
    ON_ACCENT,
    OVERLAY,
    RADIUS,
    RADIUS_SMALL,
    SUCCESS,
    SURFACE,
    SURFACE_HOVER,
    SURFACE_PRESSED,
    SURFACE_RAISED,
    TEXT,
    TEXT_DISABLED,
    TEXT_FAINT,
    TEXT_MUTED,
    rgba,
    with_alpha,
)
from zapada.app.ui.theme_images import write_indicator_marks, write_spin_arrows


def repolish(widget: QWidget) -> None:
    """Apply the style rules again after a dynamic property of `widget` changed."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


def build_style_sheet() -> str:
    arrows = write_spin_arrows(TEXT_MUTED)
    marks = write_indicator_marks(TEXT)
    faint_marks = write_indicator_marks(TEXT_FAINT)
    tokens = {
        "bg": BACKGROUND.name(), "surface": SURFACE.name(), "raised": SURFACE_RAISED.name(),
        "hover": SURFACE_HOVER.name(), "pressed": SURFACE_PRESSED.name(), "border": BORDER.name(),
        "border_strong": BORDER_STRONG.name(), "text": TEXT.name(), "muted": TEXT_MUTED.name(),
        "faint": TEXT_FAINT.name(), "disabled": rgba(TEXT_DISABLED), "accent": ACCENT.name(),
        "accent_hover": ACCENT_HOVER.name(), "accent_pressed": ACCENT_PRESSED.name(),
        "accent_text": ACCENT_TEXT.name(), "accent_soft": rgba(ACCENT_SOFT), "on_accent": ON_ACCENT.name(),
        "danger": DANGER.name(),
        "danger_hover": (DANGER.darker(115) if theme.is_light() else DANGER.lighter(115)).name(),
        "danger_line": rgba(with_alpha(DANGER, 110)), "danger_soft": rgba(with_alpha(DANGER, 22)),
        "accent_line": rgba(with_alpha(ACCENT_TEXT, 120)), "accent_faint": rgba(with_alpha(ACCENT, 16)),
        "success": SUCCESS.name(), "success_soft": rgba(with_alpha(SUCCESS, 28)), "overlay": rgba(OVERLAY),
        "radius": RADIUS, "radius_small": RADIUS_SMALL, "focus_width": theme.focus_border_width(),
        "strong_focus_width": max(2, theme.focus_border_width()),
        "font": FONT_FAMILY, "size": FONT_SIZE, "small": FONT_SIZE_SMALL, "caption": FONT_SIZE_CAPTION,
        "title": FONT_SIZE_TITLE,
        "spin_up": arrows["up"], "spin_down": arrows["down"],
        "check": marks["check"], "dot": marks["dot"],
        "check_disabled": faint_marks["check"], "dot_disabled": faint_marks["dot"],
    }
    return STYLE_TEMPLATE.format(**tokens)


STYLE_TEMPLATE = """
* {{ font-family: "{font}"; font-size: {size}px; }}
QWidget {{ background: transparent; color: {text}; }}
QMainWindow, QDialog, QStackedWidget#Pages {{ background: {bg}; }}
QDialog {{ background: {surface}; }}
QToolTip {{
    background: {hover}; color: {text}; border: 1px solid {border_strong}; border-radius: {radius_small}px;
    padding: 5px 8px; font-size: {small}px;
}}

/* View surfaces */
#HeaderBar {{ background: {bg}; border-bottom: 1px solid {border}; }}
#TransportBar {{ background: {surface}; border-top: 1px solid {border}; }}
#TransportBar[overlay="true"] {{ background: {overlay}; border: 1px solid {border_strong}; border-radius: 12px; }}
#FullscreenBar {{ background: {overlay}; border: 1px solid {border_strong}; border-radius: 12px; }}
#VideoCornerButton {{ background: {overlay}; border: 1px solid {border_strong}; border-radius: 10px; }}
#VideoCornerButton:hover {{ background: {raised}; }}
#SpeedValue {{ padding: 2px 4px; border-radius: {radius_small}px; }}
#Sidebar {{ background: {surface}; border-left: 1px solid {border}; }}
#ActivityRail {{ background: {bg}; border-left: 1px solid {border}; }}
#SidebarContent {{ background: {surface}; }}
#RailSeparator {{ background: {border}; margin: 2px 6px; }}
#SelectionBar {{ background: {raised}; border: 1px solid {border}; border-radius: {radius}px; }}
#RollToolbar {{ background: {surface}; border-top: 1px solid {border}; border-bottom: 1px solid {border}; }}
#ViewerBar {{ background: {bg}; border-top: 1px solid {border}; }}
QLabel#ViewerNotice {{ color: {accent_text}; font-size: {caption}px; }}
#NotesStatistics {{ background: {surface}; border-top: 1px solid {border}; }}
#StatisticsSeparator {{ background: {border_strong}; border: none; }}
QLabel#StatisticsMessage {{ color: {muted}; font-size: {caption}px; }}
QLabel#StatisticsMessage[tone="danger"] {{ color: {danger}; }}
#Popover {{ background: {raised}; border: 1px solid {border_strong}; border-radius: 10px; }}
#Palette {{ background: {raised}; border: 1px solid {border_strong}; border-radius: 12px; }}
#Toast {{ background: {raised}; border: 1px solid {border_strong}; border-radius: {radius}px; }}
#Toast QLabel {{ background: transparent; font-size: {size}px; }}
#EmptyState {{ background: transparent; }}

/* Text */
QLabel#Title {{ font-size: {title}px; font-weight: 600; }}
QLabel#SubTitle {{ font-size: {size}px; font-weight: 600; }}
#SectionSeparator {{ background: {border}; border: none; }}
QLabel#SectionTitle {{ font-size: {small}px; font-weight: 600; color: {muted}; }}
QLabel#HelpName {{ font-size: {small}px; font-weight: 700; color: {text}; }}
QLabel#HelpText {{ font-size: {small}px; color: {muted}; }}
QLabel#PanelTitle {{ font-size: {title}px; font-weight: 600; }}
QLabel#Muted, QLabel#muted {{ color: {muted}; }}
QLabel#Caption {{ color: {muted}; font-size: {caption}px; }}
QLabel#Time {{ color: {text}; }}
QLabel#Error {{ color: {danger}; }}

/* Text buttons */
QPushButton {{
    background: {raised}; border: 1px solid {border_strong}; border-radius: {radius}px;
    padding: 7px 14px; color: {text}; font-weight: 500;
}}
QPushButton:hover {{ background: {hover}; }}
QPushButton:pressed {{ background: {pressed}; }}
QPushButton:focus {{ border: {focus_width}px solid {accent_text}; }}
QPushButton:disabled {{ color: {faint}; background: {surface}; border-color: {border}; }}
QPushButton[variant="primary"] {{
    background: {accent}; color: {on_accent}; border: 1px solid {accent}; font-weight: 600;
}}
QPushButton[variant="primary"]:hover {{ background: {accent_hover}; border-color: {accent_hover}; }}
QPushButton[variant="primary"]:pressed {{ background: {accent_pressed}; }}
QPushButton[variant="primary"]:focus {{ border: {strong_focus_width}px solid {text}; }}
QPushButton[variant="primary"]:disabled {{ background: {surface}; color: {faint}; border-color: {border};
    font-weight: 400; }}
QPushButton[variant="ghost"] {{ background: transparent; border: 1px solid transparent; color: {muted}; }}
QPushButton[variant="ghost"]:hover {{ background: {hover}; color: {text}; }}
QPushButton[variant="danger"]:hover {{ color: {danger}; border-color: {danger}; }}
QPushButton[variant="danger-solid"] {{ background: {danger}; color: {on_accent}; border: 1px solid {danger};
    font-weight: 600; }}
QPushButton[variant="danger-solid"]:hover {{ background: {danger_hover}; border-color: {danger_hover}; }}
QPushButton[variant="danger-solid"]:focus {{ border: {strong_focus_width}px solid {text}; }}

/* Icon buttons */
QToolButton {{
    background: transparent; border: 1px solid transparent; border-radius: {radius}px; padding: 5px; color: {muted};
}}
QToolButton:hover {{ background: {hover}; color: {text}; }}
QToolButton:pressed {{ background: {pressed}; }}
QToolButton:checked {{ background: {accent_soft}; color: {accent_text}; }}
QToolButton:focus {{ border: {focus_width}px solid {accent_text}; }}
QToolButton:disabled {{ color: {faint}; }}
QToolButton[chip="true"] {{
    background: {raised}; border: 1px solid {border_strong}; color: {text}; padding: 5px 10px; font-weight: 500;
}}
QToolButton[chip="true"]:hover {{ background: {hover}; }}
QToolButton[chip="true"]:checked {{ background: {accent_soft}; border-color: {accent_text}; color: {accent_text}; }}

/* Split chip: the chip and its arrow in a single shape */
#SplitChip {{ background: {raised}; border: 1px solid {border_strong}; border-radius: {radius}px; }}
#SplitChip[on="true"] {{ background: {accent_soft}; border-color: {accent_text}; }}
#SplitChip QToolButton, #SplitChip QToolButton[chip="true"], #SplitChip QToolButton[chip="true"]:checked {{
    background: transparent; border: none; border-radius: 0; color: {text};
}}
#SplitChip[on="true"] QToolButton[chip="true"]:checked {{ color: {accent_text}; }}
#SplitChip QToolButton:hover {{ background: {hover}; }}
#SplitChip QToolButton#MetronomeOptions {{ border-left: 1px solid {border_strong}; padding: 0; }}
#SplitChip[on="true"] QToolButton#MetronomeOptions {{ border-left-color: {accent_line}; }}
QToolButton#RestorePartButton {{
    background: {bg}; border: none; border-radius: 0; color: {muted}; padding: 2px 10px; font-size: {caption}px;
}}
QToolButton#RestorePartButton:hover {{ background: {hover}; color: {text}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QToolButton#CrumbLink {{ background: transparent; border: 1px solid transparent; color: {muted}; padding: 4px 8px; }}
QToolButton#CrumbLink:hover {{ background: {hover}; color: {text}; }}
#ActivityRail QToolButton {{ border-radius: {radius}px; padding: 8px; }}
#ActivityRail QToolButton:checked {{ background: {accent_soft}; }}

/* Segmented control */
#Segmented {{ background: {bg}; border: 1px solid {border_strong}; border-radius: {radius}px; }}
#Segmented QToolButton {{
    border: none; border-radius: {radius_small}px; padding: 4px 10px; color: {muted}; font-weight: 500;
    font-size: {small}px;
}}
#Segmented QToolButton:hover {{ color: {text}; background: transparent; }}
#Segmented QToolButton:checked {{ background: {hover}; color: {text}; }}
#Segmented QToolButton:disabled, #Segmented QToolButton:disabled:hover {{ color: {disabled}; background: transparent; }}

#Segmented[size="large"] {{ border: 1px solid {border}; }}
#Segmented[size="large"] QToolButton {{ min-height: 26px; max-height: 26px; padding: 0 12px; font-size: {size}px; }}

/* Notes view of the score viewer: the annotated chord and the key */
#ScoreView[layout="notes"], #NotesView {{ background: {surface}; }}
QPushButton#UseSuggestedKey {{
    padding: 0 12px; border-radius: {radius_small}px; font-size: {size}px; font-weight: 500;
}}
QPushButton#UseSuggestedKey:focus {{ border: {focus_width}px solid {accent_text}; }}
QPushButton#KeySelect {{
    background: {raised}; border: 1px solid {border_strong}; border-radius: {radius_small}px; padding: 0;
}}
QPushButton#KeySelect:hover {{ background: {hover}; }}
QPushButton#KeySelect:focus {{ border: {focus_width}px solid {accent_text}; }}
#KeyPopup {{ background: {hover}; border: 1px solid {border_strong}; border-radius: {radius}px; }}
#KeyPopup QPushButton#KeyOption {{
    background: transparent; border: 1px solid transparent; border-radius: {radius_small}px; padding: 0 8px;
    text-align: left; font-weight: 400; color: {text};
}}
#KeyPopup QPushButton#KeyOption:hover, #KeyPopup QPushButton#KeyOption[selected="true"] {{ background: {pressed}; }}
#KeyPopup QPushButton#KeyOption:focus {{ border: {focus_width}px solid {accent_text}; }}
#KeyPopup QPushButton#KeyPopupUse {{
    background: transparent; border: 1px solid {border_strong}; border-radius: {radius_small}px; padding: 0 12px;
    color: {text}; font-weight: 500;
}}
#KeyPopup QPushButton#KeyPopupUse:hover {{ background: {pressed}; }}
#KeyPopup QPushButton#KeyPopupUse:focus {{ border: {focus_width}px solid {accent_text}; }}
QLabel#SuggestedTag {{
    color: {muted}; border: 1px solid {border_strong}; border-radius: 4px; padding: 0 4px; font-size: {caption}px;
}}

/* Stepper */
#Stepper {{ background: {raised}; border: 1px solid {border_strong}; border-radius: {radius}px; }}
#Stepper QToolButton {{ border-radius: {radius_small}px; padding: 3px; }}

/* Fields */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {bg}; border: 1px solid {border_strong}; border-radius: {radius}px; padding: 6px 10px;
    selection-background-color: {accent}; selection-color: {on_accent};
}}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{ border-color: {faint}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{
    border: {focus_width}px solid {accent_text};
}}
QLineEdit#Search {{ padding-left: 32px; background: {surface}; }}
QLineEdit#PaletteInput {{
    background: transparent; border: none; border-bottom: 1px solid {border}; border-radius: 0;
    padding: 14px 16px; font-size: 15px;
}}
QComboBox {{ padding-right: 24px; }}
QComboBox QAbstractItemView {{
    background: {raised}; border: 1px solid {border_strong}; border-radius: {radius_small}px; padding: 4px;
    selection-background-color: {hover}; selection-color: {text}; outline: none;
}}
QSpinBox, QDoubleSpinBox {{ padding-right: 28px; }}
QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: {faint}; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; width: 22px; border: none; border-left: 1px solid {border_strong};
    background: transparent;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-position: top right; border-top-right-radius: {radius_small}px; margin: 1px 1px 0 0;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-position: bottom right; border-bottom-right-radius: {radius_small}px; margin: 0 1px 1px 0;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::down-button:hover {{ background: {hover}; }}
QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed, QSpinBox::down-button:pressed,
QDoubleSpinBox::down-button:pressed {{ background: {pressed}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({spin_up}); width: 10px; height: 10px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({spin_down}); width: 10px; height: 10px; }}

/* Lists */
QListWidget, QListView, QTreeView {{ background: transparent; border: none; outline: none; }}
QListWidget::item, QListView::item {{ padding: 8px 10px; border-radius: {radius_small}px; color: {text}; }}
QListWidget::item:hover, QListView::item:hover {{ background: {hover}; }}
QListWidget::item:selected, QListView::item:selected {{ background: {accent_soft}; color: {text}; }}
QListView#PaletteList::item {{ padding: 0; }}
QTextBrowser {{ background: {surface}; border: none; }}

/* Sliders */
QSlider::groove:horizontal {{ height: 4px; background: {pressed}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: {text}; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; border: 2px solid {bg};
}}
QSlider::handle:horizontal:hover {{ background: {accent_hover}; }}
QSlider::groove:horizontal:disabled {{ background: {raised}; }}
QSlider::sub-page:horizontal:disabled {{ background: {faint}; }}

/* Thin scroll bars */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle {{ background: {pressed}; border-radius: 3px; min-height: 28px; min-width: 28px; }}
QScrollBar::handle:hover {{ background: {faint}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    width: 0; height: 0; background: transparent;
}}

/* Menus, progress, checkboxes */
QMenu {{ background: {raised}; border: 1px solid {border_strong}; border-radius: {radius}px; padding: 4px; }}
QMenu::item {{ padding: 7px 14px; border-radius: {radius_small}px; }}
QMenu::item:selected {{ background: {hover}; }}
QMenu::separator {{ height: 1px; background: {border}; margin: 4px 8px; }}
QMenu#ViewerMenu::item:disabled {{ color: {faint}; }}
QProgressBar {{ background: {pressed}; border: none; border-radius: 3px; max-height: 6px; text-align: center;
    color: transparent; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}
QCheckBox, QRadioButton {{ spacing: 8px; }}
QCheckBox:focus, QRadioButton:focus {{ color: {accent_text}; }}
/* The indicator keeps its border in every state (unchecked it stands out on the dark background); checked it keeps
   the usual light tick or dot, with no fill. */
QCheckBox::indicator, QRadioButton::indicator, QListView::indicator {{
    width: 14px; height: 14px; background: {bg}; border: 1px solid {faint};
}}
QCheckBox::indicator, QListView::indicator {{ border-radius: 4px; }}
QRadioButton::indicator {{ border-radius: 8px; }}
QCheckBox::indicator:unchecked, QRadioButton::indicator:unchecked, QListView::indicator:unchecked {{ image: none; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {muted}; }}
QCheckBox::indicator:focus, QRadioButton::indicator:focus {{ border-color: {accent_text}; }}
QCheckBox::indicator:checked, QListView::indicator:checked {{ image: url({check}); }}
QRadioButton::indicator:checked {{ image: url({dot}); }}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{ background: transparent;
    border-color: {border_strong}; }}
QCheckBox::indicator:checked:disabled {{ image: url({check_disabled}); }}
QRadioButton::indicator:checked:disabled {{ image: url({dot_disabled}); }}
#PanelTitleBar {{ background: {surface}; border-top: 1px solid {border}; }}
QStatusBar {{ background: {bg}; color: {muted}; }}

/* Jobs panel: the steps of the work */
#JobsPanel {{ background: {bg}; }}
QLabel#JobTitle {{ font-weight: 600; }}
QLabel#StepError {{ color: {danger}; font-size: {small}px; }}
#StepRow {{ border-radius: {radius_small}px; }}
#StepRow[current="true"] {{ background: {accent_faint}; }}
QLabel#StepLabel {{ color: {text}; }}
QLabel#StepLabel[state="running"] {{ font-weight: 600; }}
QLabel#StepLabel[state="pending"], QLabel#StepLabel[state="skipped"], QLabel#StepLabel[state="cancelled"] {{
    color: {faint};
}}
QLabel#StepLabel[state="failed"] {{ color: {danger}; }}
QLabel#StepDetail, QLabel#StepDuration {{ color: {muted}; }}
QPlainTextEdit#JobLog {{
    background: {bg}; border: 1px solid {border}; border-radius: {radius_small}px; padding: 6px 8px;
    font-family: "DejaVu Sans Mono", monospace; font-size: {caption}px; color: {muted};
}}
QPushButton[size="small"] {{ padding: 4px 10px; font-size: {small}px; border-radius: {radius_small}px; }}
QPushButton#OtherWork {{
    background: {accent_soft}; border: 1px solid {accent_line}; border-radius: {radius_small}px;
    color: {text}; font-size: {small}px; padding: 4px 10px; text-align: left;
}}
QPushButton#OtherWork:hover {{ background: {accent_faint}; }}
#StageRow {{ border: 1px solid transparent; border-radius: {radius}px; }}
#StageRow[tone="running"] {{ background: {surface}; border-color: {accent_line}; }}
#StageRow[tone="queued"] {{ background: {surface}; }}
#StageRow[tone="failed"] {{ background: {danger_soft}; }}
QLabel#StageLabel {{ font-weight: 600; }}
QLabel#StageLabel[tone="missing"] {{ color: {text}; }}
QLabel#StageLabel[tone="not-applicable"] {{ color: {faint}; font-weight: 500; }}
QLabel#StageStatus, QLabel#StageStall {{ color: {muted}; font-size: {small}px; }}
#ConfirmStrip {{ background: {accent_soft}; border: 1px solid {accent_line}; border-radius: {radius_small}px; }}
QLabel#ConfirmText {{ font-size: {small}px; }}
/* Progress dialog of an action (import, score, redo) */
QScrollArea#TaskScroll, QWidget#TaskRows {{ background: transparent; border: none; }}
QLabel#TaskTitle {{ font-size: {title}px; font-weight: 600; }}
#TaskRow {{ border-radius: {radius_small}px; }}
#TaskRow[state="running"] {{ background: {accent_faint}; }}
#TaskRow[state="failed"] {{ background: {danger_soft}; }}
#TaskRow:focus, #TaskPhaseHeader:focus {{ border: 1px solid {accent_line}; }}
#TaskStage {{ background: {raised}; border: 1px solid {border}; border-radius: {radius}px; }}
#TaskPhaseHeader {{ border-radius: {radius_small}px; }}
#TaskPhaseHeader:hover {{ background: {hover}; }}
QLabel#TaskLabel {{ color: {text}; }}
QLabel#TaskLabel[state="running"] {{ font-weight: 600; }}
QLabel#TaskLabel[state="pending"], QLabel#TaskLabel[state="skipped"], QLabel#TaskLabel[state="cancelled"] {{
    color: {faint};
}}
QLabel#TaskLabel[state="failed"] {{ color: {danger}; }}
QLabel#TaskDetail {{ color: {muted}; font-size: {caption}px; }}
QLabel#TaskMeta {{ color: {muted}; font-size: {small}px; }}
QLabel#TaskMeta[state="pending"], QLabel#TaskMeta[state="skipped"], QLabel#TaskMeta[state="cancelled"] {{
    color: {faint};
}}
QLabel#TaskMeta[state="running"], QLabel#TaskMeta[state="waiting"] {{ color: {accent_text}; }}
QLabel#TaskMeta[state="failed"] {{ color: {danger}; font-weight: 600; }}
QLabel#TaskWork {{ color: {muted}; }}
QLabel#TaskPhase {{ color: {text}; font-size: {small}px; font-weight: 600; }}
QLabel#TaskDescription {{ color: {faint}; font-size: {caption}px; }}
QLabel#TaskCounter {{ color: {muted}; font-size: {small}px; }}
QLabel#TaskStatus[tone="danger"] {{ color: {danger}; }}
QLabel#TaskStatus[tone="success"] {{ color: {success}; }}
QFormLayout QLabel {{ color: {muted}; }}

/* Tracks panel (mixer) and I play */
#TrackRow {{ border: 1px solid transparent; border-radius: {radius_small}px; }}
#TrackRow:hover {{ background: {raised}; }}
#TrackRow[mine="true"] {{ background: {accent_faint}; border-color: {accent_line}; }}
QLabel#TrackName {{ font-weight: 600; }}
QLabel#TrackName[dimmed="true"] {{ color: {faint}; }}
QLabel#TrackDetail {{ color: {muted}; font-size: {caption}px; }}
QLabel#MineBadge {{
    color: {accent_text}; background: {accent_soft}; font-size: {caption}px; font-weight: 600; padding: 0 6px;
    border-radius: 7px;
}}
QToolButton#MuteButton, QToolButton#SoloButton, QToolButton#SourceButton, QToolButton#StripSoundButton {{
    background: {bg}; border: 1px solid {border_strong}; border-radius: 5px; padding: 0; color: {muted};
    font-size: {caption}px; font-weight: 700;
}}
QToolButton#MuteButton:hover, QToolButton#SoloButton:hover, QToolButton#SourceButton:hover,
QToolButton#StripSoundButton:hover {{
    color: {text};
}}
QToolButton#MuteButton:checked {{ background: {danger_soft}; border-color: {danger}; color: {danger}; }}
QToolButton#SoloButton:checked, QToolButton#SourceButton:checked {{
    background: {accent_soft}; border-color: {accent_text}; color: {accent_text};
}}
QToolButton#MuteButton[inherited="true"] {{ border-style: dashed; color: {danger}; }}
QToolButton#ExpandButton, QToolButton#TrackOptions {{ border: none; padding: 0; }}

/* Multitrack view: lane headers */
#LaneHeader {{ background: {surface}; border-bottom: 1px solid {border}; border-right: 1px solid {border}; }}
#LaneHeader[selected="true"] {{ background: {raised}; }}
#LaneHeader[mine="true"] {{ background: {accent_faint}; }}
#LaneHeader[open="true"] {{ background: {accent_soft}; }}
QLabel#LaneName {{ font-weight: 600; }}
#LaneHeader[strip="true"] QLabel#LaneName {{ font-size: {caption}px; }}
#MultitrackBar {{ background: {surface}; border-bottom: 1px solid {border}; }}
#MultitrackHeaders {{ background: {surface}; }}
QLabel#LaneName[dimmed="true"] {{ color: {faint}; }}
QLabel#LaneInstrument {{ color: {muted}; font-size: {caption}px; }}
QLabel#LaneMine {{ color: {muted}; font-size: {caption}px; }}
QToolButton#LaneOpen {{ padding: 0 6px; font-size: {caption}px; }}
/* Docked mixer */
#MixerDock {{ background: {surface}; }}
#MixerBar {{ background: {surface}; border-bottom: 1px solid {border}; }}
#MixerStrips {{ background: {surface}; }}
#ChannelStrip {{ background: {surface}; border-right: 1px solid {border}; }}
#MasterStrip {{ background: {raised}; border-left: 1px solid {border_strong}; }}
QLabel#StripName {{ font-size: {caption}px; font-weight: 600; }}
QLabel#StripName[dimmed="true"] {{ color: {faint}; }}
QLabel#StripPan {{ color: {muted}; font-size: {caption}px; }}
QToolButton#StripMine {{
    background: {bg}; border: 1px solid {border_strong}; border-radius: 5px; padding: 0 6px; color: {muted};
    font-size: {caption}px; font-weight: 600;
}}
QToolButton#StripEq {{
    background: {bg}; border: 1px solid {border_strong}; border-radius: 5px; padding: 0 6px; color: {muted};
    font-size: {caption}px; font-weight: 600;
}}
QToolButton#StripEq:hover {{ color: {text}; }}
QToolButton#StripEq[active="true"] {{ background: {accent_soft}; border-color: {accent_text}; color: {accent_text}; }}
QToolButton#StripMine:hover {{ color: {text}; }}
QToolButton#StripMine:checked {{ background: {accent_soft}; border-color: {accent_text}; color: {accent_text}; }}
#MultitrackCorner {{ background: {surface}; border-bottom: 1px solid {border}; border-right: 1px solid {border}; }}
QLabel#CornerLabel {{ color: {faint}; font-size: {caption}px; }}
QLabel#CornerTitle {{ color: {muted}; font-size: {caption}px; font-weight: 600; }}
QToolButton#CornerMenuButton {{
    color: {muted}; font-size: {caption}px; font-weight: 600; padding: 1px 4px; border-radius: 4px;
}}
QToolButton#CornerMenuButton:hover {{ background: {hover}; color: {text}; }}
QFrame#QuestionCard {{
    background: {accent_faint}; border: 1px solid {accent_line}; border-radius: {radius_small}px;
}}
QPushButton[size="small"] {{ padding: 3px 10px; font-size: {small}px; }}
QToolButton#DiscardedToggle {{
    border: none; padding: 0 4px; color: {muted}; font-size: {small}px; font-weight: 600; text-align: left;
}}
QToolButton#DiscardedToggle:hover {{ color: {text}; }}
QLabel#MixStatus {{ color: {muted}; font-size: {caption}px; }}
QLabel#MixNotice, QLabel#PartNotice, QLabel#SpectrogramNotice {{
    color: {text}; background: {accent_faint}; border: 1px solid {accent_line}; border-radius: {radius_small}px;
    padding: 6px 8px; font-size: {small}px;
}}
QFrame#EmptyPartNotice {{
    background: {raised}; border: 1px solid {accent_line}; border-radius: {radius_small}px;
}}
QLabel#EmptyPartText {{ color: {text}; font-size: {title}px; background: transparent; border: none; }}
QToolButton#WorkChip {{
    background: {raised}; border: 1px solid {border}; border-radius: 11px; padding: 2px 9px; color: {muted};
    font-size: {small}px; font-weight: 500;
}}
QToolButton#WorkChip:hover {{ background: {hover}; color: {text}; }}
QToolButton#JobIndicator {{
    background: {accent_faint}; border: 1px solid {accent_line}; border-radius: 11px; padding: 2px 9px 5px 9px;
    color: {text}; font-size: {small}px; font-weight: 500;
}}
QToolButton#JobIndicator:hover {{ background: {accent_soft}; }}
QToolButton#JobIndicator[tone="failed"] {{ background: {danger_soft}; border-color: {danger_line}; color: {danger}; }}
QToolButton#JobIndicator[tone="failed"]:hover {{ background: {danger_soft}; border-color: {danger}; }}
QToolButton#PlayAlongButton {{
    background: {raised}; border: 1px solid {border_strong}; border-radius: {radius}px; padding: 3px 8px;
    color: {text}; font-weight: 600;
}}
QToolButton#PlayAlongButton:hover {{ background: {hover}; }}
QToolButton#PlayAlongButton[active="true"] {{ border-color: {accent_text}; }}
QLabel#PlayAlongLabel {{ color: {muted}; font-size: {small}px; font-weight: 600; }}
QLineEdit#PartSearch {{ background: {bg}; }}
QLineEdit#TrackNameEditor {{ padding: 1px 6px; }}
QListView#TrackNameSuggestions {{
    background: {raised}; border: 1px solid {border_strong}; border-radius: {radius}px;
}}
QListView#TrackNameSuggestions::item {{ padding: 5px 10px 5px 6px; }}
QListView#TrackNameSuggestions::item:hover, QListView#TrackNameSuggestions::item:selected {{
    background: {hover}; color: {text};
}}
QLabel#PartGroup {{ color: {faint}; font-size: {caption}px; font-weight: 600; padding-top: 4px; }}
QPushButton#PartOption {{
    background: transparent; border: 1px solid transparent; border-radius: {radius_small}px; padding: 5px 8px;
    text-align: left; font-weight: 500; color: {text};
}}
QPushButton#PartOption:hover {{ background: {hover}; }}
QPushButton#PartOption:checked {{ background: {accent_soft}; border-color: {accent_line}; }}
QPushButton#PartOption:disabled {{ color: {faint}; }}
QFrame#PartRow {{ border: 1px solid transparent; border-radius: {radius_small}px; }}
QFrame#PartRow:hover {{ background: {hover}; }}
QFrame#PartRow[current="true"] {{ background: {accent_soft}; border-color: {accent_line}; }}
QLabel#PartName {{ font-weight: 500; }}
QLabel[changed="false"], QToolButton#SpeedValue[changed="false"] {{ color: {muted}; }}
QLabel[changed="true"], QToolButton#SpeedValue[changed="true"] {{ color: {accent_text}; }}
QLabel[in_tune="true"] {{ color: {success}; }}
QLabel[in_tune="false"] {{ color: {accent_text}; }}
"""
