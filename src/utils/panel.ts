/** Whether the chat panel is on screen; a finished reply only notifies while it is not. */
let visible = false;

export const setPanelVisible = (value: boolean) => { visible = value; };
export const panelVisible = () => visible;
