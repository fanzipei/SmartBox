fn main() {
    #[cfg(windows)]
    winresource::WindowsResource::new()
        .set_icon("../desktop/smartbox.ico")
        .set("ProductName", "SmartBox")
        .set("FileDescription", "SmartBox")
        .compile()
        .unwrap();
}
