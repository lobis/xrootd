if(NOT TARGET XrdClHttpObj OR NOT TARGET xrdcp OR NOT TARGET xrdfs)
  return()
endif()

find_package(Python3 COMPONENTS Interpreter QUIET)
if(NOT Python3_Interpreter_FOUND)
  return()
endif()

add_executable(xrdcl-http-upload-buffer UploadBufferDriver.cc)
target_link_libraries(xrdcl-http-upload-buffer PRIVATE XrdClHttpObj XrdCl)
target_include_directories(xrdcl-http-upload-buffer PRIVATE ${PROJECT_SOURCE_DIR}/src)
add_test(NAME integration.XrdClHttp.Upload
  COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/cli.py"
    "$<TARGET_FILE_DIR:xrdcp>" "$<TARGET_FILE:XrdClHttp-${PLUGIN_VERSION}>"
    "$<TARGET_FILE:xrdcl-http-upload-buffer>")
set_tests_properties(integration.XrdClHttp.Upload PROPERTIES TIMEOUT 120)
